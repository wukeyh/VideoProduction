from decimal import Decimal
from html import escape


def format_number(value: int | float) -> str:
    decimal = Decimal(str(value))
    if decimal and abs(decimal) < Decimal("0.000001"):
        return f"{decimal.normalize():E}"
    text = f"{decimal:,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def render_steps(scene: dict) -> str:
    cards = [
        f'<div class="step"><span>{index:02}</span><b>{escape(item)}</b></div>'
        for index, item in enumerate(scene["items"], 1)
    ]
    return '<div class="steps">' + "".join(cards) + "</div>"


def render_bar_chart(scene: dict) -> str:
    points = scene["points"]
    values = [Decimal(str(point["value"])) for point in points]
    low, high = min(Decimal(0), *values), max(Decimal(0), *values)
    span = high - low or Decimal(1)
    baseline = (high / span * 100) if high != low else Decimal(50)
    columns = []
    for point, value in zip(points, values, strict=True):
        top = (high - max(value, Decimal(0))) / span * 100
        height = abs(value) / span * 100
        if high == low:
            top = baseline
        direction = "positive" if value >= 0 else "negative"
        color = "zero" if value == 0 else direction
        columns.append(
            f'<div class="bar-column"><strong>{escape(format_number(point["value"]))}</strong>'
            f'<div class="bar-track"><i class="bar-axis" style="top:{baseline:.6f}%"></i>'
            f'<div class="bar-fill {color}" style="top:{top:.6f}%;height:{height:.6f}%"></div></div>'
            f'<span class="chart-label">{escape(point["label"])}</span></div>'
        )
    unit = escape(scene.get("unit", ""))
    return f'<div class="chart"><div class="chart-unit">{unit}</div><div class="bar-columns">{"".join(columns)}</div></div>'


def render_line_chart(scene: dict) -> str:
    points = scene["points"]
    values = [Decimal(str(point["value"])) for point in points]
    low, high = min(values), max(values)
    span = high - low
    coords = []
    for index, value in enumerate(values):
        x = 65 + index * 770 / (len(values) - 1)
        y = 112 if span == 0 else 184 - float((value - low) / span) * 140
        coords.append((x, y))
    polyline = " ".join(f"{x:.3f},{y:.3f}" for x, y in coords)
    guides = "".join(f'<line x1="48" x2="852" y1="{y}" y2="{y}" />' for y in (44, 91, 138, 184))
    marks = []
    for point, (x, y) in zip(points, coords, strict=True):
        marks.append(
            f'<g class="line-mark"><circle cx="{x:.3f}" cy="{y:.3f}" r="6" />'
            f'<text class="line-value" x="{x:.3f}" y="{y - 17:.3f}">{escape(format_number(point["value"]))}</text>'
            f'<text class="line-label" x="{x:.3f}" y="223">{escape(point["label"])}</text></g>'
        )
    unit = escape(scene.get("unit", ""))
    return (
        f'<div class="chart"><div class="chart-unit">{unit}</div>'
        '<svg class="line-plot" viewBox="0 0 900 240" role="img" aria-label="Line chart">'
        f'<g class="line-guides">{guides}</g><polyline class="line-series" points="{polyline}" pathLength="1"/>'
        + "".join(marks)
        + "</svg></div>"
    )


def render_number(scene: dict) -> str:
    value = scene["value"]
    label = format_number(value)
    decimal = Decimal(str(value))
    precision = min(20, max(0, -decimal.normalize().as_tuple().exponent))
    return (
        '<div class="metric"><div class="metric-rule"></div>'
        f'<strong class="metric-value" data-value="{value}" data-precision="{precision}" '
        f'data-final="{escape(label, quote=True)}">{escape(label)}</strong>'
        f'<span class="metric-unit">{escape(scene.get("unit", ""))}</span></div>'
    )


def render_timeline(scene: dict) -> str:
    events = [
        '<div class="event"><i></i>'
        f'<strong>{escape(item["label"])}</strong><p>{escape(item["text"])}</p></div>'
        for item in scene["items"]
    ]
    return '<div class="events"><div class="event-track"></div>' + "".join(events) + "</div>"


def render_quote(scene: dict) -> str:
    author = scene.get("attribution", "")
    attribution = f'<figcaption>{escape(author)}</figcaption>' if author else ""
    return (
        '<figure class="quotation"><span class="quote-mark" aria-hidden="true">“</span>'
        f'<blockquote>{escape(scene["quote"])}</blockquote>{attribution}</figure>'
    )


def render_comparison(scene: dict) -> str:
    cards = [
        f'<div class="compare-card"><h2>{escape(item["label"])}</h2><p>{escape(item["text"])}</p></div>'
        for item in scene["items"]
    ]
    return '<div class="compare-grid">' + "".join(cards) + "</div>"


def render_product(scene: dict) -> str:
    features = [f'<li class="feature"><i></i>{escape(item)}</li>' for item in scene["items"]]
    return '<ul class="features">' + "".join(features) + "</ul>"


def render_visual(scene: dict) -> str:
    renderers = {
        "steps": render_steps,
        "number": render_number,
        "bar_chart": render_bar_chart,
        "line_chart": render_line_chart,
        "timeline": render_timeline,
        "quote": render_quote,
        "comparison": render_comparison,
        "product": render_product,
    }
    renderer = renderers.get(scene["layout"])
    if renderer:
        return renderer(scene)
    if scene["layout"] in {"title", "statement"}:
        return '<div class="graphic" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>'
    return ""
