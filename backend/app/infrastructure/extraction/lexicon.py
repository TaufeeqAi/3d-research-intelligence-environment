"""Names the built-in extractor recognizes in the first domain, predictive video world models.

This is a seed list, not an ontology: it lets the rule-based extractor find common datasets,
metrics and tasks without a model. Entities found by a model extractor are not limited to it.
"""

from dataclasses import dataclass

from app.domain.extraction.schema import Direction, EntityKind


@dataclass(frozen=True, slots=True)
class Term:
    name: str
    kind: EntityKind
    aliases: tuple[str, ...] = ()
    direction: Direction = "not_applicable"


TERMS: tuple[Term, ...] = (
    # metrics
    Term("FVD", "metric", ("Fréchet Video Distance", "Frechet Video Distance"), "lower_is_better"),
    Term("FID", "metric", ("Fréchet Inception Distance",), "lower_is_better"),
    Term("KVD", "metric", ("Kernel Video Distance",), "lower_is_better"),
    Term("PSNR", "metric", ("peak signal-to-noise ratio",), "higher_is_better"),
    Term("SSIM", "metric", ("structural similarity",), "higher_is_better"),
    Term("LPIPS", "metric", (), "lower_is_better"),
    Term("Inception Score", "metric", ("IS",), "higher_is_better"),
    Term("CLIPSIM", "metric", ("CLIP similarity",), "higher_is_better"),
    Term("success rate", "metric", (), "higher_is_better"),
    Term("return", "metric", ("episode return",), "higher_is_better"),
    # datasets and benchmarks
    Term("Kinetics-600", "dataset", ("K600", "Kinetics600")),
    Term("Kinetics-700", "dataset", ("K700",)),
    Term("BAIR Robot Pushing", "dataset", ("BAIR",)),
    Term("UCF-101", "dataset", ("UCF101",)),
    Term("Something-Something v2", "dataset", ("SSv2", "Something-Something V2")),
    Term("RoboNet", "dataset"),
    Term("Moving MNIST", "dataset"),
    Term("CLEVRER", "dataset"),
    Term("Cityscapes", "dataset"),
    Term("nuScenes", "dataset"),
    Term("Ego4D", "dataset"),
    Term("Open X-Embodiment", "dataset", ("OXE",)),
    Term("RT-1", "dataset"),
    Term("DMLab", "benchmark", ("DeepMind Lab",)),
    Term("Minecraft", "benchmark", ("MineRL",)),
    Term("Atari", "benchmark", ("Atari 100k", "Atari100k")),
    Term("ProcGen", "benchmark"),
    Term("DeepMind Control Suite", "benchmark", ("DMC", "Control Suite")),
    Term("CoinRun", "benchmark"),
    # tasks
    Term("video prediction", "task", ("future frame prediction",)),
    Term("video generation", "task"),
    Term("action-conditioned video prediction", "task"),
    Term("model-based reinforcement learning", "task", ("model-based RL",)),
)

BY_NAME: dict[str, Term] = {}
for _term in TERMS:
    for _name in (_term.name, *_term.aliases):
        BY_NAME.setdefault(_name.lower(), _term)
