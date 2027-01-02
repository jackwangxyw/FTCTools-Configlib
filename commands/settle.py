"""Where constrained parts really are, for Belts and Pulleys built on them.

While Fusion recomputes, a part held by assembly constraints still reads at
its previous position (or where it was inserted, after a sketch edit), so a
Belt or Pulley picked on one would be built in the wrong place, often with no
warning. So they are built from where each part was when Fusion was last idle
(position), which is right unless the edit moves the part. When it did, they
are recomputed once, after the command. Parts count as being where they are at
the end of the timeline, also when they were moved after the feature.

One recompute is all it may take: writing to an early feature makes Fusion
recompute every later one, 30 s in an assembly of 1250 steps.
"""

import contextlib

import adsk.core
import adsk.fusion

from .sketch_tools import common

app = adsk.core.Application.get()
ui = app.userInterface

EVENT_ID = 'FTCTools_Settle'
# Recomputing in a command, one with no dialog, makes it a single undo step.
CMD_ID = 'FTCTools_SettleCmd'
TITLE = 'FTCTools recompute'
# A recompute after these would be a new change, and wipe the redo history.
UNDO_CMDS = ('UndoCommand', 'RedoCommand')
IDLE_CMD = 'SelectCommand'

_handlers = []
_cmd_handlers = []
# Parts are kept by path, the names from the top level down to the part: an
# occurrence read in a compute can turn into its parent once that is over.
_computed = []        # (feature, [(path, the position it was built from)])
_known = {}           # path: position, of every part when Fusion was last idle
_current = [False]    # _known is of the active design and has its new features' parts
_known_in = [None]    # the design _known is of
_building = [None]    # while a feature recomputes: the (path, position) pairs it has read


def start():
    cmd_def = ui.commandDefinitions.addButtonDefinition(CMD_ID, TITLE, '')
    for event, base, fn in (
            (cmd_def.commandCreated, adsk.core.CommandCreatedEventHandler, _created),
            (app.registerCustomEvent(EVENT_ID), adsk.core.CustomEventHandler, lambda args: settle()),
            (app.documentActivated, adsk.core.DocumentEventHandler, _document_activated),
            (ui.commandTerminated, adsk.core.ApplicationCommandEventHandler, _command_terminated)):
        _handlers.append((event, common.on([], event, base, fn, TITLE)))
    app.fireCustomEvent(EVENT_ID)


def stop():
    # These events are on the app and outlive the add-in: take them off.
    common.remove_editing(_handlers, EVENT_ID)
    ui.commandDefinitions.itemById(CMD_ID).deleteMe()
    _cmd_handlers.clear()
    _computed.clear()
    _known.clear()
    _known_in[0] = None
    _current[0] = False


# ------------------------------------------------------- used by the features

def position(occ):
    """occ.transform2, or while a feature recomputes, where occ really is.
    Copy it before changing it."""
    if _building[0] is None:
        return occ.transform2
    path = _path(occ)
    known = _find(path)
    if known is None:
        known = occ.transform2
        if any(p[-1] == path[-1] for p in _known):
            app.log('%s: can\'t tell which part %s is now, so a Belt or Pulley on it may be '
                    'in the wrong place.' % (TITLE, ' > '.join(path)))
    _building[0].append((path, known.asArray()))
    return known


@contextlib.contextmanager
def building(feature):
    """Around the placement in a feature's compute. The feature needs a 'flip'
    parameter, which _recompute rewrites."""
    if feature.parentComponent.parentDesign != _known_in[0]:
        # Another open design's: its parts can have the same names.
        _known.clear()
        _current[0] = False
    parts = _building[0] = []
    try:
        yield
    finally:
        _building[0] = None
        _computed[:] = [c for c in _computed if not (c[0].isValid and c[0] == feature)]
        if parts:
            _computed.append((feature, parts))


def created():
    """After a feature is made: its parts may be newer than _known."""
    _current[0] = False


def _path(occ):
    names = []
    while occ is not None:
        names.insert(0, occ.name)
        occ = occ.assemblyContext
    return tuple(names)


def _find(path):
    """The part's position in _known. One that was moved into another component
    later in the timeline has another path there, with the same end."""
    if path in _known:
        return _known[path]
    for i in range(len(path)):
        found = [p for p in _known if p[i - len(path):] == path[i:]]
        if found:
            return _known[found[0]] if len(found) == 1 else None
    return None


# ------------------------------------------------------------ after a command

def _document_activated(args):
    _known.clear()
    _current[0] = False
    app.fireCustomEvent(EVENT_ID)


def _command_terminated(args):
    undo = args.commandId in UNDO_CMDS
    if undo:
        _computed.clear()
    if undo or _computed or not _current[0]:
        # Not from here: the command is still finishing.
        app.fireCustomEvent(EVENT_ID)


def settle():
    """Note where the parts are, and run the command if a feature was built
    from somewhere else."""
    design = common.design()
    # Another command is running, a part is dragged but not captured, or the
    # timeline is rolled back (also while a sketch is edited): the features
    # stay listed for the next command. A direct modeling design has no
    # timeline and never recomputes.
    if (design is None or design.designType != adsk.fusion.DesignTypes.ParametricDesignType
            or ui.activeCommand != IDLE_CMD or design.snapshots.hasPendingSnapshot
            or design.timeline.markerPosition != design.timeline.count):
        return
    _known.clear()
    _known.update(_parts(design.rootComponent.occurrences))
    _known_in[0] = design
    _current[0] = True
    if any(_misplaced(parts) for _, parts in _listed(design)):
        ui.commandDefinitions.itemById(CMD_ID).execute()
    else:
        _forget(design)


def _parts(occurrences, parent=()):
    for occ in occurrences:
        path = parent + (occ.name,)
        yield path, occ.transform2
        yield from _parts(occ.childOccurrences, path)


def _listed(design):
    """The listed features of this design. Another open design's wait until
    it is active."""
    return [c for c in _computed if c[0].isValid and c[0].parentComponent.parentDesign == design]


def _forget(design):
    _computed[:] = [c for c in _computed if c[0].isValid and c[0].parentComponent.parentDesign != design]


def _misplaced(parts):
    for path, used in parts:
        now = _find(path)
        if now is not None and any(abs(a - b) > 1e-6 for a, b in zip(now.asArray(), used)):
            return True
    return False


def _created(args):
    _cmd_handlers.clear()
    args.command.isRepeatable = False
    common.on(_cmd_handlers, args.command.execute, adsk.core.CommandEventHandler, _recompute, TITLE)


def _recompute(args):
    design = common.design()
    waiting = [feature for feature, parts in _listed(design) if _misplaced(parts)]
    _forget(design)
    # In timeline order: writing a parameter, even its own value, recomputes
    # the feature and usually the ones after it, which are then listed again.
    for feature in sorted(waiting, key=_order):
        if not any(feature == f for f, _ in _computed):
            flip = feature.parameters.itemById('flip')
            flip.value = flip.value
    _forget(design)


def _order(feature):
    """Where the feature is in the timeline. Reading the index of an item in a
    collapsed group raises (the documentation says it is -1)."""
    item = feature.timelineObject
    group = item.parentGroup
    if group is None or not group.isCollapsed:
        return item.index, 0
    return group.index, next(i for i in range(group.count) if group.item(i).entity == feature)
