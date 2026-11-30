"""Convert a DXF floor plan into an SVG background for the map.

DWG is a closed format: export to DXF from AutoCAD (SAVEAS > DXF) or convert it
with the free ODA File Converter first. Very large plans render faster in the browser
if you hide layers you do not need (dimensions, text, hatching, furniture).
"""
from __future__ import annotations

import re
from pathlib import Path


def list_layers(dxf_path: Path) -> list[dict]:
    import ezdxf
    from ezdxf import recover

    doc, _ = recover.readfile(str(dxf_path))
    counts: dict[str, int] = {}
    for e in doc.modelspace():
        counts[e.dxf.layer] = counts.get(e.dxf.layer, 0) + 1
    return sorted(
        ({"name": name, "entities": n} for name, n in counts.items()),
        key=lambda d: -d["entities"],
    )


def render_svg(dxf_path: Path, out_path: Path, hidden_layers: list[str] | None = None) -> tuple[float, float]:
    """Render modelspace to SVG. Returns (width, height) of the SVG viewBox."""
    from ezdxf import recover
    from ezdxf.addons.drawing import Frontend, RenderContext, config, layout
    from ezdxf.addons.drawing.svg import SVGBackend

    hidden = {h.lower() for h in (hidden_layers or [])}
    doc, _ = recover.readfile(str(dxf_path))
    msp = doc.modelspace()
    ctx = RenderContext(doc)
    backend = SVGBackend()
    cfg = config.Configuration(
        background_policy=config.BackgroundPolicy.OFF,
        color_policy=config.ColorPolicy.MONOCHROME_DARK_BG,
        lineweight_scaling=0.6,
    )
    Frontend(ctx, backend, config=cfg).draw_layout(
        msp, filter_func=lambda e: e.dxf.layer.lower() not in hidden
    )
    page = layout.Page(0, 0, layout.Units.mm)  # 0 = size to content
    svg = backend.get_string(page, settings=layout.Settings(output_coordinate_space=100000))
    out_path.write_text(svg, encoding="utf-8")
    return svg_size(svg)


def svg_size(svg: str) -> tuple[float, float]:
    m = re.search(r'viewBox="\s*([-\d.eE]+)[\s,]+([-\d.eE]+)[\s,]+([-\d.eE]+)[\s,]+([-\d.eE]+)', svg)
    if m:
        return float(m.group(3)), float(m.group(4))
    w = re.search(r'\bwidth="([\d.]+)', svg)
    h = re.search(r'\bheight="([\d.]+)', svg)
    return (float(w.group(1)) if w else 1000.0, float(h.group(1)) if h else 1000.0)
