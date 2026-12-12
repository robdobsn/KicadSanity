"""Getting parts into libraries: symbols, footprints and 3D models (devdocs/PLAN-PARTS.md).

One path for all three kinds of artifact:

    source -> cache -> ``PartRecord`` (artifacts + provenance) -> checks -> preview
           -> ``FixPlan`` against the library -> the usual safe apply (git-gated, on a branch)

``record``    what a part is, where it came from, what was checked
``place3d``   where a 3D model belongs on a footprint (candidates, scored)
``render``    pictures of a footprint with a model on it (KiCad does the drawing)
``addmodel``  plan: embed a model in a library footprint
"""
