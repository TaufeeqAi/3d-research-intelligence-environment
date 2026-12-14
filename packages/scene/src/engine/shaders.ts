/**
 * GLSL of the scene. Colours are linear; each fragment shader ends with three's tone mapping
 * and colour space chunks, so output is right with or without the post-processing chain.
 * Values above 1 are intentional: they are what the bloom pass picks up as glow.
 */

const NOISE = /* glsl */ `
  float hash13(vec3 p) {
    p = fract(p * 0.1031);
    p += dot(p, p.zyx + 31.32);
    return fract((p.x + p.y) * p.z);
  }
  float valueNoise(vec3 p) {
    vec3 i = floor(p);
    vec3 f = fract(p);
    vec3 u = f * f * (3.0 - 2.0 * f);
    return mix(
      mix(mix(hash13(i), hash13(i + vec3(1, 0, 0)), u.x),
          mix(hash13(i + vec3(0, 1, 0)), hash13(i + vec3(1, 1, 0)), u.x), u.y),
      mix(mix(hash13(i + vec3(0, 0, 1)), hash13(i + vec3(1, 0, 1)), u.x),
          mix(hash13(i + vec3(0, 1, 1)), hash13(i + vec3(1, 1, 1)), u.x), u.y),
      u.z);
  }
  float fbm(vec3 p) {
    float sum = 0.0;
    float amplitude = 0.5;
    for (int octave = 0; octave < 5; octave++) {
      sum += amplitude * valueNoise(p);
      p = p * 2.03 + vec3(1.7, 9.2, 3.4);
      amplitude *= 0.5;
    }
    return sum;
  }
`;

// ----------------------------------------------------------------------------- nodes
export const NODE_VERTEX = /* glsl */ `
  attribute vec3 aColor;
  // x: visible (0..1), y: level (dimming, 0..1), z: glow (0..1), w: flagged (0 or 1)
  attribute vec4 aState;
  uniform float uOutline;
  varying vec3 vNormal;
  varying vec3 vView;
  varying vec3 vColor;
  varying vec4 vState;
  // Height on the node's own shape (-1..1), for scan lines that stay with the node.
  varying float vBand;
  // A number of each node's own (0..1), so nodes do not shimmer in step.
  varying float vSeed;

  void main() {
    // Hidden nodes shrink to nothing; lit ones swell a little.
    float grow = aState.x * (1.0 + 0.2 * aState.z);
    vec3 p = position * grow * (1.0 + uOutline);
    #ifdef USE_INSTANCING
      mat4 world = modelMatrix * instanceMatrix;
      vSeed = fract(float(gl_InstanceID) * 0.6180339887);
    #else
      mat4 world = modelMatrix;
      vSeed = 0.5;
    #endif
    vec4 mv = viewMatrix * world * vec4(p, 1.0);
    vNormal = normalize(mat3(viewMatrix) * mat3(world) * normal);
    vView = -mv.xyz;
    vColor = aColor;
    vState = aState;
    vBand = position.y;
    gl_Position = projectionMatrix * mv;
  }
`;

export const NODE_FRAGMENT = /* glsl */ `
  uniform vec3 uBackground;
  uniform float uHighContrast;
  uniform float uOutlinePass;
  uniform vec3 uOutlineColor;
  uniform float uTime;
  // 1 lets the shells shimmer; 0 (reduced motion) keeps them still.
  uniform float uShimmer;
  varying vec3 vNormal;
  varying vec3 vView;
  varying vec3 vColor;
  varying vec4 vState;
  varying float vBand;
  varying float vSeed;

  void main() {
    if (vState.x < 0.01) discard;
    if (uOutlinePass > 0.5) {
      gl_FragColor = vec4(mix(uBackground, uOutlineColor, vState.y), 1.0);
      #include <tonemapping_fragment>
      #include <colorspace_fragment>
      return;
    }
    vec3 n = normalize(vNormal);
    vec3 v = normalize(vView);
    if (dot(n, v) < 0.0) n = -n;
    // Key light from the upper right of the view, so shapes read the same from any angle.
    vec3 l = normalize(vec3(0.35, 0.8, 0.5));
    float diffuse = max(dot(n, l), 0.0);
    vec3 base = vColor;
    vec3 colour;
    if (uHighContrast > 0.5) {
      // Flat, opaque and outlined: nothing glows, so shape and colour carry everything.
      colour = base * (0.6 + 0.5 * diffuse);
    } else {
      float facing = clamp(dot(n, v), 0.0, 1.0);
      // A node is a light inside a shell: an energy core, brightest where the surface faces
      // the viewer, and a fresnel rim in a lighter tint of the kind colour. The rim is the
      // only part above 1, so it is what the bloom pass turns into glow; the core stays crisp.
      float core = 0.2 + 0.5 * facing * facing;
      float rim = pow(1.0 - facing, 2.4);
      vec3 tint = mix(base, vec3(1.0), 0.5);
      colour = base * core * (0.8 + 0.25 * diffuse) + tint * rim * 2.6;
      // Thin scan lines across each shell, drifting upwards, and a slow flicker of each
      // node's own: a hologram, alive but not noisy. Time stands still under reduced motion.
      float scan = pow(0.5 + 0.5 * sin(vBand * 24.0 - uTime * 2.2 + vSeed * 6.2832), 10.0);
      colour += tint * scan * (0.1 + 0.18 * facing);
      float flicker = 0.5 + 0.5 * sin(uTime * (1.1 + vSeed) + vSeed * 40.0);
      colour *= 1.0 + uShimmer * (0.07 * flicker - 0.035);
      // Lit nodes (selection, its neighbours, a path) glow from the rim inwards.
      colour += tint * vState.z * (0.35 + 1.9 * rim) + base * vState.z * 0.45;
    }
    colour = mix(uBackground, colour, vState.y);
    gl_FragColor = vec4(colour, 1.0);
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
  }
`;

// ------------------------------------------------------------------------------ flow
export const FLOW_VERTEX = /* glsl */ `
  attribute vec3 aStart;
  attribute vec3 aEnd;
  attribute vec3 aColor;
  // x: start offset along the edge (0..1), y: speed (world units per second), z: alpha,
  // w: width
  attribute vec4 aParams;
  uniform float uTime;
  uniform float uPixelRatio;
  // Drawing buffer size, in device pixels.
  uniform vec2 uResolution;
  uniform float uWidth;
  varying vec3 vColor;
  varying float vAlpha;
  varying vec2 vUv;

  void main() {
    vec3 span = aEnd - aStart;
    float spanLength = max(length(span), 0.001);
    float t = fract(aParams.x + uTime * aParams.y / spanLength);
    // In after leaving the source, out before the target: pulses run between nodes rather
    // than out of them.
    float fade = smoothstep(0.03, 0.14, t) * (1.0 - smoothstep(0.82, 0.95, t));
    vAlpha = aParams.z * fade;
    vColor = aColor;
    vUv = position.xy;
    mat4 viewProjection = projectionMatrix * modelViewMatrix;
    vec4 head = viewProjection * vec4(aStart + span * t, 1.0);
    vec4 origin = viewProjection * vec4(aStart, 1.0);
    if (vAlpha < 0.002 || head.w <= 0.0 || origin.w <= 0.0) {
      // Nothing to draw: a degenerate quad outside the view.
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
      return;
    }
    // The pulse is laid out on screen, in pixels: a head and a tail pointing back towards
    // the source, a third of the way travelled and never longer than a short streak.
    vec2 halfResolution = 0.5 * uResolution;
    vec2 headPx = head.xy / head.w * halfResolution;
    vec2 back = origin.xy / origin.w * halfResolution - headPx;
    float travelled = length(back);
    vec2 direction = travelled > 0.001 ? -back / travelled : vec2(1.0, 0.0);
    float tail = min(clamp(travelled * 0.35, 6.0 * uPixelRatio, 44.0 * uPixelRatio), travelled);
    float width = uWidth * aParams.w * uPixelRatio;
    vec2 across = vec2(-direction.y, direction.x);
    vec2 offset = direction * mix(-tail, width, position.x) + across * position.y * width;
    gl_Position = head;
    gl_Position.xy += offset / halfResolution * head.w;
  }
`;

export const FLOW_FRAGMENT = /* glsl */ `
  varying vec3 vColor;
  varying float vAlpha;
  varying vec2 vUv;

  void main() {
    float along = clamp(vUv.x, 0.0, 1.0);
    float across = abs(vUv.y);
    // A comet: a tail that tapers and fades towards the source, and a hot head.
    float taper = mix(0.3, 1.0, along);
    float body = pow(along, 1.7) * (1.0 - smoothstep(taper * 0.45, taper, across));
    float head = smoothstep(0.78, 1.0, along) * (1.0 - smoothstep(0.0, 0.95, across));
    float a = (body * 0.8 + head * 1.7) * vAlpha;
    if (a < 0.003) discard;
    vec3 colour = mix(vColor, vec3(1.0), 0.25 * head);
    // Above 1 at the head, so the bloom pass gives it a glow.
    gl_FragColor = vec4(colour * a * 2.3, 1.0);
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
  }
`;

// --------------------------------------------------------------------------- backdrop
export const NEBULA_VERTEX = /* glsl */ `
  varying vec3 vDirection;
  void main() {
    vDirection = position;
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * mv;
  }
`;

export const NEBULA_FRAGMENT = /* glsl */ `
  uniform float uTime;
  uniform float uIntensity;
  uniform vec3 uBase;
  varying vec3 vDirection;
  ${NOISE}

  void main() {
    vec3 d = normalize(vDirection);
    float drift = uTime * 0.006;
    float clouds = fbm(d * 2.1 + vec3(drift, 0.0, -drift));
    float wisps = fbm(d * 4.7 + vec3(7.3, 1.1, 4.2));
    // A faint galactic band, gently warped, gives the sky a direction.
    float band = exp(-pow(d.y * 3.0 + 0.35 * sin(d.x * 2.6 + d.z * 1.3), 2.0));
    vec3 colour = uBase;
    colour += vec3(0.055, 0.022, 0.11) * smoothstep(0.42, 0.86, clouds);
    colour += vec3(0.012, 0.06, 0.085) * smoothstep(0.48, 0.9, wisps);
    colour += vec3(0.03, 0.04, 0.075) * band * (0.4 + 0.6 * wisps);
    gl_FragColor = vec4(colour * uIntensity, 1.0);
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
  }
`;

export const STAR_VERTEX = /* glsl */ `
  attribute float aSize;
  attribute float aSeed;
  attribute vec3 aColor;
  uniform float uTime;
  uniform float uPixelRatio;
  varying vec3 vColor;
  varying float vTwinkle;

  void main() {
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * mv;
    vTwinkle = 0.72 + 0.28 * sin(uTime * (0.5 + aSeed * 1.6) + aSeed * 40.0);
    vColor = aColor;
    gl_PointSize = aSize * uPixelRatio;
  }
`;

export const STAR_FRAGMENT = /* glsl */ `
  varying vec3 vColor;
  varying float vTwinkle;

  void main() {
    float r = length(gl_PointCoord - 0.5);
    float a = smoothstep(0.5, 0.0, r);
    a *= a;
    if (a < 0.01) discard;
    gl_FragColor = vec4(vColor * a * vTwinkle, 1.0);
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
  }
`;

// ---------------------------------------------------------------------------- markers
export const RING_VERTEX = /* glsl */ `
  varying vec2 vUv;
  void main() {
    #ifdef USE_INSTANCING
      mat4 world = modelMatrix * instanceMatrix;
    #else
      mat4 world = modelMatrix;
    #endif
    // Billboard: the quad always faces the camera, at the size the world matrix gives it.
    vec4 centre = viewMatrix * world * vec4(0.0, 0.0, 0.0, 1.0);
    float size = length(world[0].xyz);
    centre.xy += position.xy * size;
    vUv = uv;
    gl_Position = projectionMatrix * centre;
  }
`;

export const RING_FRAGMENT = /* glsl */ `
  uniform vec3 uColor;
  uniform float uOpacity;
  uniform float uTime;
  uniform float uPulse;
  uniform float uReticle;
  varying vec2 vUv;

  // A line of the given half width around d = 0, anti-aliased to one pixel at any size.
  float line(float d, float halfWidth) {
    float aa = fwidth(d);
    return 1.0 - smoothstep(halfWidth - aa, halfWidth + aa, abs(d));
  }

  void main() {
    vec2 p = vUv * 2.0 - 1.0;
    float r = length(p);
    float a = 0.0;
    if (uReticle > 0.5) {
      // The selection, as a heads-up display marks a target: two crisp rings, a ring of
      // ticks turning slowly between them (every sixth one longer), and four brackets
      // turning the other way outside.
      float angle = atan(p.y, p.x);
      a += line(r - 0.5, 0.011) * 1.25;
      a += line(r - 0.64, 0.006) * 0.75;
      float cells = (angle + uTime * 0.22) / 6.28318 * 48.0;
      float nearest = floor(cells + 0.5);
      float aaCells = fwidth(cells);
      float tick = 1.0 - smoothstep(0.1 - aaCells, 0.1 + aaCells, abs(cells - nearest));
      float major = 1.0 - step(0.5, mod(nearest, 6.0));
      float inner = mix(0.7, 0.68, major);
      float outer = mix(0.75, 0.8, major);
      float aaR = fwidth(r);
      float band = smoothstep(inner - aaR, inner + aaR, r)
        * (1.0 - smoothstep(outer - aaR, outer + aaR, r));
      a += tick * band * mix(0.55, 1.0, major);
      float bracket = smoothstep(0.83, 0.87, abs(cos((angle - uTime * 0.16) * 2.0)));
      a += bracket * line(r - 0.88, 0.009) * 1.1;
      if (uPulse > 0.5) {
        // A ripple leaving the inner ring, and the faintest fill behind the node.
        float t = fract(uTime * 0.45);
        a += line(r - (0.5 + t * 0.42), 0.008) * (1.0 - t) * 0.7;
        a += (1.0 - smoothstep(0.0, 0.5, r)) * 0.05;
      }
    } else {
      a += line(r - 0.58, 0.012);
    }
    a *= uOpacity;
    if (a < 0.003) discard;
    gl_FragColor = vec4(uColor * a, 1.0);
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
  }
`;

// ----------------------------------------------------------------------------- floor
export const SWEEP_VERTEX = /* glsl */ `
  // A unit disc, scaled to the floor by its world matrix.
  varying vec2 vPosition;
  void main() {
    vPosition = position.xy;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

export const SWEEP_FRAGMENT = /* glsl */ `
  uniform float uTime;
  uniform vec3 uColor;
  uniform float uOpacity;
  varying vec2 vPosition;

  void main() {
    float r = length(vPosition);
    if (r > 1.0) discard;
    // A radar beam turning over the floor, its trail fading behind it; under reduced motion
    // time stands still and so does the beam.
    float behind = mod(uTime * 0.35 - atan(vPosition.y, vPosition.x), 6.28318);
    float trail = exp(-behind * 2.6);
    float beam = 1.0 - smoothstep(0.0, 0.035, behind);
    float fade = smoothstep(0.06, 0.2, r) * (1.0 - smoothstep(0.75, 1.0, r));
    float a = (trail * 0.8 + beam * 0.9) * fade * uOpacity;
    if (a < 0.002) discard;
    gl_FragColor = vec4(uColor * a, 1.0);
    #include <tonemapping_fragment>
    #include <colorspace_fragment>
  }
`;
