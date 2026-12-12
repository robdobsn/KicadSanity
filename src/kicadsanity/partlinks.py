"""A part's numbers as links to the distributor's page, and what a person hovering over a part
wants to read about it (2026-10-21: "parts listed - e.g. C14486 for an LCSC part - could
actually be a link and go to the LCSC page ... hovering over a part could give the
description for the part (and any other useful fields)").

``links(fields)`` takes the part-number fields as ``partfields`` reads them (any of the names
boards and libraries use) and gives ``[{"text", "url", "who"}]``; ``hover(...)`` the lines to
show on hover.
"""

from __future__ import annotations

from urllib.parse import quote

from . import partfields

LCSC_PAGE = "https://www.lcsc.com/product-detail/{code}.html"
JLC_PAGE = "https://jlcpcb.com/partdetail/{code}"  # JLCPCB's own assembly stock (C99000...)
LCSC_SEARCH = "https://www.lcsc.com/search?q={q}"
MOUSER_PAGE = "https://www.mouser.com/ProductDetail/{q}"
FARNELL_SEARCH = "https://www.farnell.com/search?st={q}"


def lcsc_url(code: str) -> str:
    code = (code or "").strip().upper()
    if not partfields.is_lcsc_number(code):
        return ""
    return (JLC_PAGE if code.startswith("C9900") else LCSC_PAGE).format(code=code)


def url(who: str, number: str) -> str:
    """The page for a number: 'lcsc', 'mouser', 'farnell', or 'mpn' (a search at LCSC)."""
    number = (number or "").strip()
    if not number:
        return ""
    if who == "lcsc":
        return lcsc_url(number)
    q = quote(number, safe="")
    return {"mouser": MOUSER_PAGE, "farnell": FARNELL_SEARCH,
            "mpn": LCSC_SEARCH}.get(who, "").format(q=q)  # fmt: skip


def links(fields: dict[str, str], mpn: str = "", lcsc: str = "") -> list[dict]:
    """The part's numbers, each with its page: LCSC first (what JLCPCB assembles from)."""
    numbers = [("lcsc", lcsc or partfields.lcsc(fields)),
               ("mpn", mpn or partfields.mpn(fields)),
               ("mouser", partfields.mouser(fields)),
               ("farnell", partfields.farnell(fields))]  # fmt: skip
    out = []
    for who, number in numbers:
        page = url(who, number)
        if number and page:
            out.append({"text": number, "url": page, "who": who})
    return out


def hover(value: str = "", description: str = "", fields: dict[str, str] | None = None,
          footprint: str = "", datasheet: str = "") -> str:  # fmt: skip
    """What a person hovering over a part reads: description, value, maker and numbers, the
    footprint, the datasheet - the lines there is something for."""
    fields = fields or {}
    maker, mpn = partfields.manufacturer(fields), partfields.mpn(fields)
    lines = [description.strip(),
             f"Value: {value}" if value and value != mpn else "",
             " ".join(x for x in (maker, mpn) if x),
             f"LCSC {partfields.lcsc(fields)}" if partfields.lcsc(fields) else "",
             f"Mouser {partfields.mouser(fields)}" if partfields.mouser(fields) else "",
             f"Farnell {partfields.farnell(fields)}" if partfields.farnell(fields) else "",
             f"Footprint: {footprint.split(':')[-1]}" if footprint else "",
             f"Datasheet: {datasheet}" if datasheet and datasheet != "~" else ""]  # fmt: skip
    return "\n".join(line for line in lines if line)


# the cell for a row's links and its hover text, for a NiceGUI / Quasar table slot: the row
# carries "links" ([{"text", "url"}]) and "hover"; a click on a link does not open the row
LINKS_CELL = (
    '<q-td :props="props">'
    '<a v-for="l in props.row.links || []" :key="l.url" :href="l.url" target="_blank" '
    'rel="noopener" class="q-mr-sm" @click.stop>{{ l.text }}</a>'
    '<q-tooltip v-if="props.row.hover" style="white-space: pre-line; font-size: 0.85em">'
    "{{ props.row.hover }}</q-tooltip></q-td>"
)


def hover_cell(content: str = "{{ props.value }}") -> str:
    """A plain cell that shows the row's hover text."""
    return ('<q-td :props="props">' + content
            + '<q-tooltip v-if="props.row.hover" style="white-space: pre-line; '
            'font-size: 0.85em">{{ props.row.hover }}</q-tooltip></q-td>')  # fmt: skip
