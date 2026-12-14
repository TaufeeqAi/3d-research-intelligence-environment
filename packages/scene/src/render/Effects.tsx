import {
  Bloom,
  EffectComposer,
  Noise,
  SMAA,
  ToneMapping,
  Vignette,
} from "@react-three/postprocessing";
import { BlendFunction, ToneMappingMode } from "postprocessing";
import { HalfFloatType } from "three";

import type { SceneQuality } from "../types";

interface EffectsProps {
  quality: SceneQuality;
}

/**
 * Only light above 1 blooms: node rims, lit nodes, flow pulses and the selection halo, which
 * the shaders push there on purpose. Labels and node cores stay below it, so glow never
 * blurs text.
 */
const BLOOM = { luminanceThreshold: 0.92, luminanceSmoothing: 0.22, radius: 0.72 } as const;

/**
 * The finish: bloom turns the bright parts of lit nodes and particles into glow, a vignette
 * pulls the eye to the centre, and (at high quality) a whisper of grain keeps large dark areas
 * from banding. Rendered in half float, so values above 1 survive until tone mapping. Off under
 * high contrast and at low quality, where the renderer tone maps directly.
 */
export function Effects({ quality }: EffectsProps) {
  if (quality === "high") {
    return (
      <EffectComposer multisampling={0} frameBufferType={HalfFloatType} enableNormalPass={false}>
        <Bloom mipmapBlur intensity={1.25} {...BLOOM} />
        <Vignette offset={0.3} darkness={0.68} />
        <Noise premultiply blendFunction={BlendFunction.SOFT_LIGHT} opacity={0.1} />
        <ToneMapping mode={ToneMappingMode.ACES_FILMIC} />
        <SMAA />
      </EffectComposer>
    );
  }
  return (
    <EffectComposer multisampling={0} frameBufferType={HalfFloatType} enableNormalPass={false}>
      <Bloom mipmapBlur intensity={1.1} {...BLOOM} />
      <Vignette offset={0.3} darkness={0.68} />
      <ToneMapping mode={ToneMappingMode.ACES_FILMIC} />
    </EffectComposer>
  );
}
