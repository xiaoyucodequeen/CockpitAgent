"""Non-intrusive, click-only adapters for running AppAgent on an IVI screen."""

from .elements import SemanticVisualElementProvider, VisualElement, VisualElementProvider
from .labeling import draw_numbered_elements
from .synthetic_xml import build_synthetic_xml

__all__ = [
    "VisualElement",
    "VisualElementProvider",
    "SemanticVisualElementProvider",
    "build_synthetic_xml",
    "draw_numbered_elements",
]
