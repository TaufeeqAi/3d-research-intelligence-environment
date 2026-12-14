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


def table_paper(title: str, method: str, dataset: str, fvd: str) -> bytes:
    """A one-page paper whose results table reports ``method``'s FVD on ``dataset``, for
    comparing results across papers."""
    builder = PdfBuilder(title=title)
    page = builder.page()
    page.text(72, 60, title, size=16, bold=True)
    page.text(72, 84, "Eve Modeller", size=10)
    page.text(72, 110, "Abstract", size=11, bold=True)
    top = page.paragraph(
        72, 126, f"We present {method}, a video prediction model evaluated on {dataset}."
    )
    page.text(72, top + 6, "1 Experiments", size=12, bold=True)
    top = page.paragraph(
        72, top + 26, f"{method} achieves an FVD of {fvd} on {dataset} in our experiments."
    )
    page.text(72, top + 4, f"Table 1: Video prediction on {dataset}.", size=9)
    table_top = top + 22
    page.rule(72, 400, table_top)
    page.text(80, table_top + 4, "Method", size=9, bold=True)
    page.text(220, table_top + 4, "FVD", size=9, bold=True)
    page.rule(72, 400, table_top + 18)
    page.text(80, table_top + 22, method, size=9)
    page.text(220, table_top + 22, fvd, size=9)
    page.rule(72, 400, table_top + 38)
    page.text(72, table_top + 52, "References", size=12, bold=True)
    page.text(72, table_top + 72, "[1] F. Author. Video prediction benchmarks. 2024.", size=9)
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


@dataclass(frozen=True, slots=True)
class ResultTable:
    """A booktabs results table: a caption, a header row and one row per method."""

    caption: str
    columns: Sequence[str]
    rows: Sequence[Sequence[str]]


def _draw_table(page: Page, top: float, table: ResultTable) -> float:
    """Draw the table under ``top``; returns the top of what follows it."""
    page.text(72, top + 4, table.caption, size=9)
    table_top = top + 22
    page.rule(72, 400, table_top)
    for column, name in enumerate(table.columns):
        page.text(80 + column * 110, table_top + 4, name, size=9, bold=True)
    page.rule(72, 400, table_top + 18)
    for index, row in enumerate(table.rows):
        for column, value in enumerate(row):
            page.text(80 + column * 110, table_top + 22 + index * 14, value, size=9)
    bottom = table_top + 22 + len(table.rows) * 14 + 2
    page.rule(72, 400, bottom)
    return bottom + 8


def article(
    title: str,
    authors: Sequence[str],
    abstract: str,
    sections: Sequence[tuple[str, str]],
    references: Sequence[str],
    *,
    table: ResultTable | None = None,
) -> bytes:
    """A one-page paper: numbered sections, an optional results table under the last one,
    then a numbered reference list.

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
    if table is not None:
        top = _draw_table(page, top, table)
    page.text(72, top + 6, "References", size=12, bold=True)
    top += 26
    for number, entry in enumerate(references, start=1):
        page.text(72, top, f"[{number}] {entry}", size=9)
        top += 13
    if top > page.height - 36:
        raise ValueError(f"{title!r} does not fit on one page")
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


# ------------------------------------------------------------------- themed corpus
# Six papers in two groups that share no dataset, metric, task or author: three on video
# prediction for robot manipulation and three on driving video generation. In each group one
# paper cites another by number only. The GraphRAG tests and the fixture benchmark in
# tests/data/graphrag_benchmark read them.
GRASPDREAM_ENTRY = (
    "M. Grip and N. Arm. GraspDream: Action-Conditioned Video Prediction for Grasping. 2025."
)
LANEGEN_ENTRY = "T. Lane and U. Road. LaneGen: Lane-Aware Driving Video Generation. 2025."

GRASPDREAM_PROPOSES = (
    "We propose GraspDream, an action-conditioned video prediction model for robot grasping."
)
GRASPDREAM_BAIR = "GraspDream reaches an SSIM of 0.86 and a PSNR of 24.6 on BAIR Robot Pushing."
PUSHWORLD_PROPOSES = (
    "We propose PushWorld, a video prediction model trained on RoboNet that predicts the "
    "outcome of a push."
)
PUSHWORLD_BAIR = "PushWorld reaches an SSIM of 0.84 and an LPIPS of 0.071 on BAIR Robot Pushing."
ARMCAST_BUILDS_ON_GRASPDREAM = (
    "We extend the action-conditioned predictor of [1] with a hierarchy of latent states."
)
ARMCAST_PROPOSES = "We propose ArmCast, a hierarchical forecaster for robot arms."
ARMCAST_BAIR = (
    "Fine-tuned on BAIR Robot Pushing, ArmCast keeps an SSIM above 0.80 for 30 predicted frames."
)
LANEGEN_PROPOSES = (
    "We propose LaneGen, a video generation model conditioned on lane maps from nuScenes."
)
LANEGEN_FVD = "LaneGen reaches an FVD of 152 on nuScenes."
CITYROLL_PROPOSES = (
    "We propose CityRoll, a video generation model for city streets trained on Cityscapes."
)
CITYROLL_FRAMES = "CityRoll generates clips of 24 frames at 512 by 256 pixels."
CITYROLL_FVD = (
    "On nuScenes the generated drives score an FVD of 141, the lowest among the compared "
    "generators."
)
TRAFFICTWIN_BUILDS_ON_LANEGEN = (
    "We condition our generator on lane maps in the same way as [1] and add agents that follow "
    "traffic rules."
)
TRAFFICTWIN_PROPOSES = "We propose TrafficTwin, a traffic-aware video generation model."
TRAFFICTWIN_FVD = "Adding rule-following agents lowers the FVD on nuScenes from 152 to 133."


def themed_papers() -> dict[str, bytes]:
    """Two groups of three papers, for community detection and corpus-level questions."""
    return {
        "graspdream": article(
            "GraspDream: Action-Conditioned Video Prediction for Grasping",
            ["Mara Grip", "Nils Arm"],
            "We predict how a scene changes while a robot grasps an object.",
            [
                (
                    "Introduction",
                    "Robots that plan grasps need to foresee the effect of their actions. "
                    f"{GRASPDREAM_PROPOSES}",
                ),
                (
                    "Method",
                    "The gripper command is encoded with each frame, and ten future frames are "
                    "predicted from two observed ones.",
                ),
                ("Experiments", GRASPDREAM_BAIR),
            ],
            ["P. Pixel. Stochastic variational frame forecasting. 2018."],
            table=ResultTable(
                "Table 1: Action-conditioned video prediction on BAIR Robot Pushing.",
                ["Method", "SSIM", "PSNR"],
                [["SV2P", "0.79", "22.1"], ["GraspDream", "0.86", "24.6"]],
            ),
        ),
        "pushworld": article(
            "PushWorld: Learning Pushing Dynamics from Video",
            ["Omar Push", "Pia Robot"],
            "We learn how pushed objects move from videos of a robot arm.",
            [
                (
                    "Introduction",
                    f"Pushing objects is a basic manipulation skill. {PUSHWORLD_PROPOSES}",
                ),
                (
                    "Method",
                    "A recurrent latent model rolls the push forward for eight steps and decodes "
                    "each step into a frame.",
                ),
                ("Experiments", PUSHWORLD_BAIR),
            ],
            ["Q. Contact. Physics of planar pushing. 2016."],
            table=ResultTable(
                "Table 1: Video prediction on BAIR Robot Pushing.",
                ["Method", "SSIM", "PSNR"],
                [["PushWorld", "0.84", "23.9"]],
            ),
        ),
        "armcast": article(
            "ArmCast: Long-Horizon Forecasting for Robot Arms",
            ["Rui Forecast", "Sia Motion"],
            "We forecast long sequences of frames for planning robot arm motions.",
            [
                (
                    "Introduction",
                    "Forecasting many steps ahead lets an arm plan whole manipulation sequences. "
                    f"{ARMCAST_BUILDS_ON_GRASPDREAM} {ARMCAST_PROPOSES}",
                ),
                (
                    "Method",
                    "A slow latent state summarizes the task while a fast one predicts the next "
                    "frame. The whole model is first pretrained on the RoboNet collection of "
                    "robot videos.",
                ),
                ("Experiments", ARMCAST_BAIR),
            ],
            [GRASPDREAM_ENTRY],
        ),
        "lanegen": article(
            "LaneGen: Lane-Aware Driving Video Generation",
            ["Tao Lane", "Uma Road"],
            "We generate driving video that keeps to the road layout.",
            [
                (
                    "Introduction",
                    "Driving simulators need video that respects lanes and junctions. "
                    f"{LANEGEN_PROPOSES}",
                ),
                (
                    "Method",
                    "Lane maps are rendered into the first frame, and sixteen frames are "
                    "denoised at once.",
                ),
                ("Experiments", LANEGEN_FVD),
            ],
            ["V. Map. High-definition maps for automated driving. 2020."],
            table=ResultTable(
                "Table 1: Video generation on nuScenes.",
                ["Method", "FVD"],
                [["DriveGAN", "231"], ["LaneGen", "152"]],
            ),
        ),
        "cityroll": article(
            "CityRoll: Generating City Drives at Scale",
            ["Wen City", "Xia Street"],
            "We generate long drives through crowded city streets.",
            [
                (
                    "Introduction",
                    f"Urban driving scenes are crowded and varied. {CITYROLL_PROPOSES}",
                ),
                ("Method", f"{CITYROLL_FRAMES} Consecutive clips share their boundary frames."),
                ("Experiments", CITYROLL_FVD),
            ],
            ["Y. Urban. Street scene understanding. 2016."],
        ),
        "traffictwin": article(
            "TrafficTwin: Digital Twins of Road Traffic",
            ["Zed Traffic", "Ana Twin"],
            "We build digital twins of road traffic that move like real vehicles.",
            [
                (
                    "Introduction",
                    "A digital twin of traffic must reproduce how vehicles move. "
                    f"{TRAFFICTWIN_BUILDS_ON_LANEGEN} {TRAFFICTWIN_PROPOSES}",
                ),
                (
                    "Method",
                    "Each agent follows a lane and keeps a safe gap to the vehicle ahead.",
                ),
                ("Experiments", TRAFFICTWIN_FVD),
            ],
            [LANEGEN_ENTRY],
        ),
    }


# The corpus of the research intelligence tests: results that disagree across papers, and a
# critique of one of them.
CRITIQUE_TITLE = "Long Rollouts of Latent Video Models"
CRITIQUE = (
    "However, WorldSim drifts on Kinetics-600 after sixty-four frames, which raises its FVD "
    "well above the reported value."
)


def intelligence_papers() -> dict[str, bytes]:
    """Five papers. WorldSim reports FVD on Kinetics-600 (with a baseline row); two other papers
    report different FVD for WorldSim on BAIR robot pushing; PushSim reports FVD on BAIR only;
    a critique says WorldSim's number does not hold on long rollouts."""
    return {
        "worldsim": sample_paper(),
        "bair_a": table_paper(
            "WorldSim on Robot Pushing", "WorldSim", "BAIR Robot Pushing", "120.0"
        ),
        "bair_b": table_paper(
            "Revisiting WorldSim for Robot Pushing", "WorldSim", "BAIR Robot Pushing", "131.5"
        ),
        "pushsim": table_paper(
            "PushSim: Video Prediction for Robot Pushing", "PushSim", "BAIR Robot Pushing", "88.2"
        ),
        "critique": article(
            CRITIQUE_TITLE,
            ["Gil Critic"],
            "We study long rollouts of latent video world models.",
            [("Analysis", CRITIQUE)],
            [WORLDSIM_ENTRY],
        ),
    }
