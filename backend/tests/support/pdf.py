"""A minimal PDF writer for tests: text in the standard Helvetica fonts and horizontal rules.

Tests build their documents instead of checking in binary fixtures, so the expected text,
positions and tables are visible next to the assertions that rely on them.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

_CHAR_WIDTH = 0.5  # rough Helvetica advance per point of font size, for line wrapping


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


@dataclass
class Page:
    width: float
    height: float
    operations: list[str] = field(default_factory=list)

    def text(
        self, x: float, top: float, value: str, *, size: float = 10, bold: bool = False
    ) -> None:
        """Write one line of text whose top edge is ``top`` points below the page top."""
        font = "F2" if bold else "F1"
        baseline = self.height - top - size * 0.8
        self.operations.append(
            f"BT /{font} {size} Tf {x:.2f} {baseline:.2f} Td ({_escape(value)}) Tj ET"
        )

    def paragraph(
        self, x: float, top: float, value: str, *, width: float = 468, size: float = 10
    ) -> float:
        """Write wrapped text; returns the top of the next line after it."""
        limit = max(int(width / (size * _CHAR_WIDTH)), 10)
        line: list[str] = []
        for word in value.split():
            if line and len(" ".join([*line, word])) > limit:
                self.text(x, top, " ".join(line), size=size)
                top += size * 1.25
                line = []
            line.append(word)
        if line:
            self.text(x, top, " ".join(line), size=size)
            top += size * 1.25
        return top + size * 0.6

    def rule(self, x0: float, x1: float, top: float, *, thickness: float = 0.5) -> None:
        y = self.height - top
        self.operations.append(f"{thickness} w {x0:.2f} {y:.2f} m {x1:.2f} {y:.2f} l S")


class PdfBuilder:
    def __init__(
        self,
        width: float = 612,
        height: float = 792,
        title: str | None = None,
        author: str | None = None,
    ) -> None:
        self.width = width
        self.height = height
        self.title = title
        self.author = author
        self.pages: list[Page] = []

    def page(self) -> Page:
        page = Page(self.width, self.height)
        self.pages.append(page)
        return page

    def build(self) -> bytes:
        objects: list[bytes] = []

        def add(body: bytes) -> int:
            objects.append(body)
            return len(objects)

        catalog = add(b"")  # filled in below
        pages_id = add(b"")
        regular = add(
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
        )
        bold = add(
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
            b"/Encoding /WinAnsiEncoding >>"
        )
        kids: list[int] = []
        for page in self.pages:
            stream = "\n".join(page.operations).encode("latin-1")
            content = add(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
            kids.append(
                add(
                    (
                        f"<< /Type /Page /Parent {pages_id} 0 R "
                        f"/MediaBox [0 0 {self.width} {self.height}] "
                        f"/Resources << /Font << /F1 {regular} 0 R /F2 {bold} 0 R >> >> "
                        f"/Contents {content} 0 R >>"
                    ).encode()
                )
            )
        objects[catalog - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()
        kid_refs = " ".join(f"{kid} 0 R" for kid in kids)
        objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kid_refs}] /Count {len(kids)} >>".encode()
        entries = [
            f"/{key} ({_escape(value)})"
            for key, value in (("Title", self.title), ("Author", self.author))
            if value
        ]
        info = add(f"<< {' '.join(entries)} >>".encode() if entries else b"<< >>")

        output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: list[int] = []
        for number, body in enumerate(objects, start=1):
            offsets.append(len(output))
            output += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
        xref = len(output)
        output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
        for offset in offsets:
            output += f"{offset:010d} 00000 n \n".encode()
        output += (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R /Info {info} 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode()
        return bytes(output)


INTRODUCTION = (
    "Predicting the future of a scene from video is a central problem for embodied agents. "
    "In this paper we ask whether a single latent dynamics model can generate long, consistent "
    "video rollouts conditioned on actions. We propose WorldSim, a video world model that "
    "predicts future frames in a learned latent space."
)
METHOD = (
    "WorldSim encodes each frame with a convolutional tokenizer and predicts the next latent "
    "state with a transformer conditioned on the previous action. Training uses a reconstruction "
    "loss and a latent prediction loss."
)
RESULTS = (
    "WorldSim achieves an FVD of 94.1 on Kinetics-600, outperforming the baseline by a wide "
    "margin. On average, PSNR improves from 24.1 to 26.3 when the latent dynamics model is used."
)
LIMITATIONS = (
    "Our model fails on rollouts longer than 64 frames, where errors accumulate and objects "
    "drift. We did not evaluate on real robot data."
)
CONCLUSION = "We presented WorldSim, a latent video world model with strong FVD on Kinetics-600."


def sample_paper(*, title: str = "WorldSim: Latent Video World Models", marker: str = "") -> bytes:
    """A two-page paper with sections, a booktabs table and a reference list.

    ``marker`` is added to the method text so a test can make bytes unique.
    """
    builder = PdfBuilder(title=title)
    page = builder.page()
    page.text(72, 60, title, size=16, bold=True)
    page.text(72, 84, "Ada Researcher and Ben Scientist", size=10)
    page.text(72, 110, "Abstract", size=11, bold=True)
    top = page.paragraph(
        72, 126,
        "We study video world models for embodied prediction. WorldSim reaches an FVD of 94.1 "
        "on Kinetics-600.",
    )  # fmt: skip
    page.text(72, top + 6, "1 Introduction", size=12, bold=True)
    top = page.paragraph(72, top + 26, INTRODUCTION)
    page.text(72, top + 6, "2 Method", size=12, bold=True)
    top = page.paragraph(72, top + 26, METHOD + (f" {marker}" if marker else ""))
    page.text(72, top + 6, "3 Experiments", size=12, bold=True)
    top = page.paragraph(72, top + 26, RESULTS)
    page.text(72, top + 4, "Table 1: Video prediction on Kinetics-600.", size=9)
    table_top = top + 22
    page.rule(72, 400, table_top)
    page.text(80, table_top + 4, "Method", size=9, bold=True)
    page.text(220, table_top + 4, "FVD", size=9, bold=True)
    page.text(320, table_top + 4, "PSNR", size=9, bold=True)
    page.rule(72, 400, table_top + 18)
    rows = [("Baseline", "120.5", "24.1"), ("WorldSim", "94.1", "26.3")]
    for index, (method, fvd, psnr) in enumerate(rows):
        row_top = table_top + 22 + index * 14
        page.text(80, row_top, method, size=9)
        page.text(220, row_top, fvd, size=9)
        page.text(320, row_top, psnr, size=9)
    page.rule(72, 400, table_top + 22 + len(rows) * 14 + 2)

    second = builder.page()
    second.text(72, 60, "4 Limitations", size=12, bold=True)
    top = second.paragraph(72, 80, LIMITATIONS)
    second.text(72, top + 6, "5 Conclusion", size=12, bold=True)
    top = second.paragraph(72, top + 26, CONCLUSION)
    second.text(72, top + 6, "References", size=12, bold=True)
    second.text(72, top + 26, "[1] A. Author. Video prediction with transformers. 2023.", size=9)
    return builder.build()


def second_paper(*, marker: str = "") -> bytes:
    """A different paper on a different dataset, for questions that span two papers."""
    title = "DreamFlow: Diffusion World Models for Driving"
    builder = PdfBuilder(title=title)
    page = builder.page()
    page.text(72, 60, title, size=16, bold=True)
    page.text(72, 84, "Cara Engineer and Dan Analyst", size=10)
    page.text(72, 110, "Abstract", size=11, bold=True)
    top = page.paragraph(
        72, 126,
        "We present DreamFlow, a diffusion world model for autonomous driving scenes. DreamFlow "
        "reaches an FVD of 142.7 on nuScenes.",
    )  # fmt: skip
    page.text(72, top + 6, "1 Introduction", size=12, bold=True)
    top = page.paragraph(
        72, top + 26,
        "Driving simulators need long and controllable video rollouts. We ask whether a "
        "diffusion model conditioned on ego trajectories can replace an autoregressive "
        "transformer for this task.",
    )  # fmt: skip
    page.text(72, top + 6, "2 Method", size=12, bold=True)
    top = page.paragraph(
        72, top + 26,
        "DreamFlow denoises a sequence of latent frames with a spatio-temporal U-Net "
        "conditioned on the ego trajectory. Sampling uses 50 denoising steps with "
        "classifier-free guidance." + (f" {marker}" if marker else ""),
    )  # fmt: skip
    page.text(72, top + 6, "3 Experiments", size=12, bold=True)
    top = page.paragraph(
        72, top + 26,
        "DreamFlow achieves an FVD of 142.7 on nuScenes with 8 context frames. Training takes "
        "six days on 16 GPUs, which is the main cost of the approach.",
    )  # fmt: skip
    second = builder.page()
    second.text(72, 60, "4 Limitations", size=12, bold=True)
    top = second.paragraph(
        72, 80,
        "DreamFlow is slow at inference, taking 12 seconds per rollout, and it was evaluated "
        "only on daytime scenes.",
    )  # fmt: skip
    second.text(72, top + 6, "References", size=12, bold=True)
    second.text(72, top + 26, "[1] B. Writer. Diffusion models for video. 2024.", size=9)
    return builder.build()


def article(
    title: str,
    authors: Sequence[str],
    abstract: str,
    sections: Sequence[tuple[str, str]],
    references: Sequence[str],
) -> bytes:
    """A one-page paper: numbered sections, then a numbered reference list.

    The authors are printed under the title and stored in the document metadata, as a
    publisher's PDF does.
    """
    builder = PdfBuilder(title=title, author=", ".join(authors))
    page = builder.page()
    page.text(72, 60, title, size=16, bold=True)
    page.text(72, 84, " and ".join(authors), size=10)
    page.text(72, 110, "Abstract", size=11, bold=True)
    top = page.paragraph(72, 126, abstract)
    for number, (heading, body) in enumerate(sections, start=1):
        page.text(72, top + 6, f"{number} {heading}", size=12, bold=True)
        top = page.paragraph(72, top + 26, body)
    page.text(72, top + 6, "References", size=12, bold=True)
    top += 26
    for number, entry in enumerate(references, start=1):
        page.text(72, top, f"[{number}] {entry}", size=9)
        top += 13
    return builder.build()


# Reference entries for the two fixture papers, as another paper would print them.
WORLDSIM_ENTRY = "A. Researcher and B. Scientist. WorldSim: Latent Video World Models. 2025."
DREAMFLOW_ENTRY = "C. Engineer and D. Analyst. DreamFlow: Diffusion World Models for Driving. 2025."

# Sentences that cite the fixture papers by number only, as most papers do: text search for
# "WorldSim" or "DreamFlow" cannot find them.
TERRANAV_BUILDS_ON_WORLDSIM = (
    "We adopt the latent transformer dynamics of [1] as our predictor and add a value head for "
    "search."
)
ROADDREAM_BUILDS_ON_DREAMFLOW = (
    "Our denoiser follows the trajectory-conditioned diffusion design of [1] and extends it with "
    "a memory of past frames."
)
OMNIWORLD_CITES_BOTH = (
    "Latent autoregressive predictors [1] and diffusion-based simulators [2] are the two dominant "
    "designs."
)
OMNIWORLD_ON_WORLDSIM = (
    "Transformer dynamics over learned latents [1] give fast rollouts but drift after a few dozen "
    "frames."
)
OMNIWORLD_ON_DREAMFLOW = (
    "Simulators that denoise latent frames along a planned trajectory [2] produce sharp frames "
    "at a high sampling cost."
)
TERRANAV_SUCCESS = (
    "TerraNav reaches a success rate of 81 percent on the indoor navigation suite, compared with "
    "64 percent for model-free search [2]."
)


def citing_papers() -> dict[str, bytes]:
    """Four papers around the two fixture papers: three cite them, one cites neither."""
    return {
        "terranav": article(
            "TerraNav: Planning Through Learned Video Dynamics",
            ["Eve Planner", "Finn Robotics"],
            "We plan robot navigation by searching over imagined futures.",
            [
                (
                    "Introduction",
                    "Planning with imagined rollouts needs a model that stays consistent over "
                    f"many steps. {TERRANAV_BUILDS_ON_WORLDSIM} We propose TerraNav, a planner "
                    "that searches over predicted latent states.",
                ),
                (
                    "Method",
                    "The planner samples action sequences and scores the predicted latents with "
                    "a learned value. Rollouts are 16 steps long.",
                ),
                ("Experiments", TERRANAV_SUCCESS),
            ],
            [WORLDSIM_ENTRY, "G. Search. Model-free search for indoor navigation. 2022."],
        ),
        "roaddream": article(
            "RoadDream: Long-Horizon Driving Video Synthesis",
            ["Hana Driver", "Ivo Vision"],
            "We generate minutes of coherent driving video from a single route.",
            [
                (
                    "Introduction",
                    "Driving scenes change slowly but must stay coherent for minutes. "
                    f"{ROADDREAM_BUILDS_ON_DREAMFLOW} We propose RoadDream, a long-horizon "
                    "driving video generator.",
                ),
                (
                    "Method",
                    "A memory bank stores latent summaries of earlier clips. The denoiser "
                    "attends to the memory at every step.",
                ),
                (
                    "Experiments",
                    "RoadDream keeps an FVD below 160 for rollouts of two minutes on nuScenes.",
                ),
            ],
            [DREAMFLOW_ENTRY],
        ),
        "omniworld": article(
            "OmniWorld: A Survey of Video World Models",
            ["Jade Survey"],
            "We review how video world models are built and evaluated.",
            [
                (
                    "Introduction",
                    f"World models learn to predict how scenes evolve. {OMNIWORLD_CITES_BOTH}",
                ),
                ("Autoregressive Models", OMNIWORLD_ON_WORLDSIM),
                ("Diffusion Models", OMNIWORLD_ON_DREAMFLOW),
            ],
            [
                WORLDSIM_ENTRY,
                DREAMFLOW_ENTRY,
                "K. Recurrent. Recurrent state space models for control. 2019.",
            ],
        ),
        "pixelleap": article(
            "PixelLeap: Fast Frame Interpolation",
            ["Lena Flow"],
            "We interpolate video frames in real time.",
            [
                (
                    "Introduction",
                    "Frame interpolation fills in frames between two observations. We propose "
                    "PixelLeap, which uses optical flow and a light refinement network [1].",
                ),
                (
                    "Experiments",
                    "PixelLeap interpolates at 120 frames per second on a single GPU.",
                ),
            ],
            ["M. Pyramid. Optical flow estimation with pyramids. 2018."],
        ),
    }
