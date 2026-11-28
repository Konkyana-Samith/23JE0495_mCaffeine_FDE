from pathlib import Path

from fastapi.templating import Jinja2Templates

from app.services.extraction import METHOD_LABELS
from app.services.parsing import format_date, format_inr, format_qty, format_ts, paise_to_plain

templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))
templates.env.globals.update(
    inr=format_inr, d=format_date, ts=format_ts, qty=format_qty, plain=paise_to_plain,
    method_label=lambda m: METHOD_LABELS.get(m, m),
)
