"""A library's Parts tab (PLAN-LIBVIEW §5): each part as an entry - symbol, footprint, 3D model
side by side as pictures that grow under the mouse and open a viewer when clicked - and which
boards use it.

The pictures are made by KiCad in the background (``pictures``), the first time the library's
tab is opened; until one is ready its place says so.
"""

from __future__ import annotations

import math
from pathlib import Path

from nicegui import app, background_tasks, ui

from . import libview, partlinks, pictures, uitask

URL = "/kcs-pictures"
PAGE = 100
_CSS = """
.kcs-thumb { width: 200px; height: 150px; transition: transform .15s ease; cursor: zoom-in;
             border-radius: 4px; border: 1px solid #e0e0e0; }
.kcs-thumb:hover { transform: scale(2.6); z-index: 50; position: relative;
                   box-shadow: 0 8px 28px rgba(0,0,0,.35); }
.kcs-dark { background: #001023; }
.kcs-light { background: #ffffff; }
"""


def serve() -> None:
    """Make the picture cache reachable by the page (once, when the app starts)."""
    pictures.home().mkdir(parents=True, exist_ok=True)
    app.add_static_files(URL, str(pictures.home()))


def _url(w: pictures.Wanted) -> str:
    return f"{URL}/{w.path.name}"


# one row per part, as compact as the Symbols table; the arrow folds out its pictures
_HEADER = """
<q-tr :props="props">
  <q-th auto-width><q-checkbox v-model="props.selected" dense /></q-th>
  <q-th auto-width />
  <q-th v-for="col in props.cols" :key="col.name" :props="props">{{ col.label }}</q-th>
</q-tr>
"""
_BODY = """
<q-tr :props="props">
  <q-td auto-width><q-checkbox v-model="props.selected" dense /></q-td>
  <q-td auto-width>
    <q-btn size="sm" flat round dense :icon="props.expand ? 'expand_less' : 'expand_more'"
           @click="props.expand = !props.expand" />
  </q-td>
  <q-td v-for="col in props.cols" :key="col.name" :props="props">
    <q-badge v-if="col.name == 'used'" :color="props.row.used_color" class="q-pa-xs"
             style="white-space: normal">{{ col.value }}</q-badge>
    <span v-else-if="col.name == 'name'">{{ col.value }}<q-tooltip v-if="props.row.hover"
          style="white-space: pre-line; font-size: 0.85em">{{ props.row.hover }}</q-tooltip></span>
    <span v-else-if="col.name == 'description'"
          :title="props.row.description_full">{{ col.value }}</span>
    <span v-else>{{ col.value }}</span>
  </q-td>
</q-tr>
<q-tr v-if="props.expand" :props="props">
  <q-td colspan="100%" style="background: #fafafa">
    <div class="row q-gutter-md items-start no-wrap q-py-xs">
      <div v-for="p in props.row.pics" :key="p.which" class="column items-center">
        <div class="text-caption text-grey-7">{{ p.label }}</div>
        <img v-if="p.url" :src="p.url" :class="'kcs-thumb ' + p.tone" style="object-fit: contain"
             @click="$parent.$emit('view', props.row.id, p.which)" />
        <div v-else class="kcs-thumb flex flex-center text-caption text-grey-6"
             style="cursor: default">{{ p.note }}</div>
      </div>
      <div class="column q-gutter-xs" style="max-width: 460px; white-space: normal">
        <div v-for="d in props.row.details" class="text-caption">{{ d }}</div>
        <div v-if="props.row.links && props.row.links.length" class="text-caption">
          <a v-for="l in props.row.links" :key="l.url" :href="l.url" target="_blank"
             rel="noopener" class="q-mr-sm">{{ l.text }}</a>
        </div>
      </div>
    </div>
  </q-td>
</q-tr>
"""


_WHO = {"MPN": "mpn", "LCSC Part #": "lcsc", "Mouser #": "mouser", "Farnell #": "farnell"}
# a part's place in the standards list, as the Library tab's column says it
STANDING = {"core": "standard", "kit": "standard (kit)", "retired": "retired"}


def _short(text: str, most: int = 60) -> str:
    text = (text or "").strip()
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


def _row(index: int, e: libview.Entry, wanted: dict) -> dict:
    kind = {"part": "", "footprint": "(footprint only) ", "model": "(3D model file) "}[e.kind]
    users = "; ".join(u for u in (e.symbol_users, e.footprint_users) if u)
    if e.kind == "part":
        footprint = Path(e.footprint_file).stem if e.footprint else e.footprint_note
    else:
        footprint = Path(e.footprint_file).stem if e.footprint_file else ""
    if e.models:
        model = "embedded" if all(m.startswith("kicad-embed://") for m in e.models) else "file"
    else:
        model = "–" if e.kind != "model" else "loose file"
    details = []
    if e.description:
        details.append(e.description)
    if e.footprint and e.footprint_note:
        details.append("! " + e.footprint_note)
    if e.shared_with:
        details.append("Its footprint is shared with: " + ", ".join(e.shared_with))
    details += [f"3D: {m}" for m in e.models]
    if e.derives_from:
        details.append(f"Derives from {e.derives_from}")
    if e.derived_by:
        details.append("Derived by " + ", ".join(e.derived_by))
    details += [f"{k}: {v}" for k, v in e.part_numbers.items()
                if not partlinks.url(_WHO.get(k, ""), v)]  # (the others are links, below)
    details.append("Used by: " + (users or f"no board of the {e.boards_known} KiCadSanity knows"))
    pics = []
    for label, which, tone in (("Symbol", "symbol", "kcs-light"),
                               ("Footprint", "footprint", "kcs-dark"),
                               ("3D model", "3d", "kcs-light")):  # fmt: skip
        w = wanted.get(which)
        if w is None:
            note = {"symbol": "no symbol", "footprint": "no footprint", "3d": "no 3D model"}[which]
            pics.append({"label": label, "which": which, "tone": tone, "url": "", "note": note,
                         "final": True})  # fmt: skip
            continue
        state = w.state
        pics.append({"label": label, "which": which, "tone": tone,
                     "url": _url(w) if state == "ready" else "",
                     "note": "KiCad could not draw it" if state == "failed" else "being drawn…",
                     "final": state == "failed"})  # fmt: skip
    return {
        "id": str(index), "name": kind + e.name,
        "where": e.symbol_library or e.footprint_library or Path(e.model_file).parent.name,
        "value": e.value if e.value != e.name else "", "footprint": footprint, "model": model,
        "description": _short(e.description), "description_full": e.description or "",
        "standard": STANDING.get(e.standard, ""),
        "links": partlinks.links(e.part_numbers),
        "hover": partlinks.hover(e.value if e.value != e.name else "", e.description,
                                 e.part_numbers, e.footprint_field),
        "used": users or "no board", "used_color": "positive" if users else "grey-6",
        "pics": pics, "details": details,
    }  # fmt: skip


class LibViewTab:
    def __init__(self, dashboard):
        self.dashboard = dashboard

    @property
    def state(self):
        return self.dashboard.state

    # .. the entries, and their pictures being made ..

    def entries(self, lib: dict) -> list[libview.Entry] | None:
        cat = self.state.parts_index.get("catalogue")
        if cat is None:
            return None
        held = self.state.lib_entries.get(lib["path"])
        if held is None or held[0] is not cat:  # a new scan: a new catalogue
            held = (cat, libview.entries(cat, Path(lib["path"]), self.dashboard.env))
            self.state.lib_entries[lib["path"]] = held
            self.start_pictures(lib["path"], held[1])
        return held[1]

    def start_pictures(self, path: str, entries: list) -> None:
        job = self.state.picture_jobs.setdefault(path, {})
        if job.get("running"):
            return
        job.update(running=True, done=0, total=0, error="")
        env = self.dashboard.env

        def progress(done: int, total: int) -> None:
            job.update(done=done, total=total)

        async def work() -> None:
            try:
                await uitask.io_bound(pictures.make_all, env, entries, progress)
            except Exception as e:  # say it; the entries stay usable without pictures
                job["error"] = f"{type(e).__name__}: {e}"
            finally:
                job["running"] = False

        background_tasks.create(work())

    # .. the tab ..

    def panel(self, key: str, lib: dict) -> None:
        ui.add_css(_CSS)
        found = self.entries(lib)
        if found is None:
            ui.label("The parts appear after the first full scan.").classes("text-grey-7")
            return
        view = self.state.folds.setdefault(f"libview:{lib['path']}", {"unused": False})
        env = self.dashboard.env
        wanted = [pictures.wanted_for(e, env) for e in found]  # (reads files: once a draw)
        job = self.state.picture_jobs.get(lib["path"], {})
        ui.label(
            "Each part: its symbol, footprint and 3D model, and the boards that use it. The "
            "arrow shows the pictures - one grows while the mouse is on it, a click opens the "
            "viewer. Tick parts to remove them."
        ).classes("text-caption text-grey-8")
        status = ui.label("").classes("text-caption text-grey-7")
        with ui.row().classes("items-center q-gutter-md w-full"):
            unused = ui.checkbox("only parts no board uses", value=view["unused"])
            search = ui.input(placeholder="Filter parts…").props("dense clearable outlined")
            ui.space()
            boards_too = ui.checkbox("also parts boards use").tooltip(
                "Remove a part even if a board uses it. The board keeps its own copy, but "
                "'Update from library' will no longer find it."
            )  # fmt: skip
            delete = ui.button("Delete chosen…", icon="delete").props("no-caps outline")
            delete.mark("delete-chosen")
        counts = ui.label("").classes("text-caption text-grey-7")
        columns = [
            {"name": "name", "label": "Part", "field": "name", "sortable": True, "align": "left"},
            {"name": "where", "label": "Sub-library", "field": "where", "sortable": True,
             "align": "left"},
            {"name": "value", "label": "Value", "field": "value", "sortable": True,
             "align": "left"},
            {"name": "description", "label": "Description", "field": "description",
             "sortable": True, "align": "left", "style": "max-width: 320px"},
            {"name": "standard", "label": "Standard", "field": "standard", "sortable": True,
             "align": "left"},
            {"name": "footprint", "label": "Footprint", "field": "footprint", "sortable": True,
             "align": "left"},
            {"name": "model", "label": "3D", "field": "model", "sortable": True, "align": "left"},
            {"name": "used", "label": "Used by", "field": "used", "sortable": True,
             "align": "left"},
        ]  # fmt: skip
        table = ui.table(columns=columns, rows=[], row_key="id", selection="multiple",
                         pagination={"rowsPerPage": PAGE},
                         on_select=lambda _: chosen_changed())  # fmt: skip
        table.classes("w-full").props(
            f"dense flat wrap-cells :rows-per-page-options='[25, 50, {PAGE}, 250, 0]'"
        ).mark("libparts")
        table.add_slot("header", _HEADER)
        table.add_slot("body", _BODY)
        table.bind_filter_from(search, "value")
        table.on("view", lambda e: self.viewer(found[int(e.args[0])], e.args[1]))

        def rows() -> list[dict]:
            return [_row(i, e, wanted[i]) for i, e in enumerate(found)
                    if not view["unused"] or not e.used]  # fmt: skip

        def show() -> None:
            table.rows = rows()
            table.update()
            used = sum(1 for e in found if e.used)
            known = found[0].boards_known if found else 0
            counts.text = (f"{len(table.rows)} of {len(found)} entries · {used} used by the "
                           f"{known} boards KiCadSanity knows")  # fmt: skip
            chosen_changed()

        def chosen_changed() -> None:
            n = len(table.selected)
            delete.text = f"Delete chosen ({n})…" if n else "Delete chosen…"
            delete.set_enabled(bool(n))

        def toggled() -> None:
            view["unused"] = bool(unused.value)
            show()

        unused.on_value_change(lambda _: toggled())
        delete.on_click(lambda: self.delete(lib, [found[int(r["id"])] for r in table.selected],
                                            bool(boards_too.value)))  # fmt: skip
        show()

        def refresh() -> None:  # pictures that became ready since the page was drawn
            if job.get("error"):
                status.text = f"The pictures could not be made: {job['error']}"
            elif job.get("running") and job.get("total"):
                status.text = (f"KiCad is drawing the pictures: {job['done']} of {job['total']} "
                               "steps (3D views take longest; this happens once).")  # fmt: skip
            else:
                status.text = ""
            changed = False
            for row in table.rows:
                for pic in row["pics"]:
                    if pic["url"] or pic.get("final"):
                        continue
                    w = wanted[int(row["id"])][pic["which"]]
                    if w is not None and w.state == "ready":
                        pic["url"], changed = _url(w), True
                    elif w is not None and w.state == "failed":
                        pic.update(note="KiCad could not draw it", final=True)
                        changed = True
            if changed:
                table.update()

        refresh()
        ui.timer(2.0, refresh)

    def delete(self, lib: dict, chosen: list, boards_too: bool) -> None:
        """Remove the chosen parts: worked out and shown first, made on one press, undoable."""
        from . import fixes, ui_manifest

        if not chosen:
            return
        cat = self.state.parts_index.get("catalogue")
        root = Path(lib["path"])

        def evaluate(_cat) -> ui_manifest.Evaluation:
            return ui_manifest.Evaluation(libview.plan_delete(cat, root, chosen, boards_too),
                                          undo_is_enough=True)  # fmt: skip

        def make(plan) -> list:
            return fixes.apply(plan, False, f"remove {len(chosen)} part(s) from {root.name}",
                               undo_is_enough=True)  # fmt: skip

        names = ", ".join(e.name for e in chosen[:4]) + (" …" if len(chosen) > 4 else "")
        ui_manifest.ManifestPanel(self.dashboard).improvement(
            f"Remove {len(chosen)} part(s): {names}",
            "Each chosen part's symbol, and its footprint and 3D model when nothing else that "
            "stays uses them. Nothing is written until you press the button; 'Undo this' (or "
            "'Undo last change') puts every file back.",
            evaluate, make, catalogue=False, scope=lib["path"], key=f"{lib['path']}|delete",
        )  # fmt: skip

    # .. the viewer ..

    def viewer(self, e: libview.Entry, start: str) -> None:
        wanted = pictures.wanted_for(e, self.dashboard.env)
        env = self.dashboard.env
        with self.dashboard.overlay:
            with ui.dialog() as dialog, ui.card().classes("w-full").style("max-width: 1000px"):
                with ui.row().classes("items-center w-full no-wrap"):
                    ui.label(e.name).classes("text-h6 col")
                    ui.button(icon="close", on_click=dialog.close).props("flat round dense")
                with ui.tabs().props("dense align=left") as tabs:
                    for name, label in (("symbol", "Symbol"), ("footprint", "Footprint"),
                                        ("3d", "3D model")):  # fmt: skip
                        ui.tab(name, label=label)
                with ui.tab_panels(tabs, value=start).classes("w-full"):
                    for which in ("symbol", "footprint"):
                        with ui.tab_panel(which):
                            self.zoomable(wanted.get(which), which)
                    with ui.tab_panel("3d"):
                        w = wanted.get("3d")
                        if w is None:
                            ui.label("This part has no 3D model.").classes("text-grey-7")
                        else:
                            if w.state == "ready":
                                ui.image(_url(w)).classes("w-64").props("fit=contain")
                            holder = ui.column().classes("w-full")
                            with holder:
                                ui.label("Getting the model ready to turn…").classes(
                                    "text-caption text-grey-7")  # fmt: skip
                            file = Path(e.footprint_file or e.footprint_elsewhere)

                            async def turnable() -> None:
                                made = await uitask.io_bound(pictures.glb, env, file)
                                holder.clear()
                                with holder:
                                    if made is None:
                                        ui.label("KiCad could not make a 3D view of it.").classes(
                                            "text-negative")  # fmt: skip
                                        return
                                    ui.label("Drag to turn, scroll to zoom.").classes(
                                        "text-caption text-grey-7")  # fmt: skip
                                    # KiCad's glTF: metres, y up, the part where it sits on the
                                    # scratch board (100, 100 mm). The scene: z up - so in mm,
                                    # turned upright, the part moved to the middle
                                    with ui.scene(width=900, height=520, grid=False,
                                                  background_color="#d8dde3") as scene:  # fmt: skip
                                        scene.gltf(f"{URL}/{made.name}").scale(1000).rotate(
                                            math.pi / 2, 0, 0).move(-100, 100, 0)  # fmt: skip
                                    scene.move_camera(x=0, y=-30, z=25, look_at_x=0,
                                                      look_at_y=0, look_at_z=0)  # fmt: skip

                            background_tasks.create(turnable())
        dialog.open()

    def zoomable(self, w: pictures.Wanted | None, which: str) -> None:
        if w is None or w.state != "ready":
            ui.label("No picture (yet)." if w is not None else f"No {which}.").classes(
                "text-grey-7")  # fmt: skip
            return
        zoom = ui.slider(min=1, max=8, step=0.5, value=2).props("label-always").classes("w-64")
        with ui.scroll_area().style("height: 560px").classes(
            "w-full " + ("kcs-dark" if which == "footprint" else "kcs-light")
        ):  # fmt: skip
            image = ui.image(_url(w)).props("fit=contain")
        image.bind_style_from(zoom, "value", lambda z: f"width: {z * 400}px")
