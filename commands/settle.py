"""A second recompute for Belts and Pulleys on parts that constraints move.

While Fusion recomputes, a part held by assembly constraints still reads at
its previous position (or where it was inserted, after a sketch edit), so a
Belt or Pulley picked on one is built in the wrong place, often with no
warning. Once the command that caused the recompute is done the part reads
right, so each feature built from a position that has changed since is
recomputed then. That one sees parts at their final position, also when they
were moved after the feature in the timeline.
"""

import adsk.core

from .sketch_tools import common

app = adsk.core.Application.get()
ui = app.userInterface

EVENT_ID = 'FTCTools_Settle'
# Recomputing in a command, one with no dialog, makes it a single undo step.
CMD_ID = 'FTCTools_SettleCmd'
# A recompute after these would be a new change, and wipe the redo history.
UNDO_CMDS = ('UndoCommand', 'RedoCommand')
IDLE_CMD = 'SelectCommand'

_handlers = []
_cmd_handlers = []
_computed = []   # (feature, [(occurrence, its position when the feature computed)])


def start():
    cmd_def = ui.commandDefinitions.addButtonDefinition(CMD_ID, 'FTCTools recompute', '')
    _handlers.append((cmd_def.commandCreated, common.on(
        [], cmd_def.commandCreated, adsk.core.CommandCreatedEventHandler, _created, 'FTCTools recompute')))
    for event, base, fn in (
            (app.registerCustomEvent(EVENT_ID), adsk.core.CustomEventHandler, lambda args: settle()),
            (ui.commandTerminated, adsk.core.ApplicationCommandEventHandler, _command_terminated)):
        _handlers.append((event, common.on([], event, base, fn, 'FTCTools recompute')))


def stop():
    # commandTerminated is on the UI and outlives the add-in: take it off.
    common.remove_editing(_handlers, EVENT_ID)
    ui.commandDefinitions.itemById(CMD_ID).deleteMe()
    _cmd_handlers.clear()
    _computed.clear()


def used(feature, entities):
    """Called from a feature's compute: the picks it is being built from. The
    feature needs a 'flip' parameter, which settle rewrites."""
    _computed[:] = [c for c in _computed if not (c[0].isValid and c[0] == feature)]
    parts = []
    for entity in entities:
        occ = entity.assemblyContext if entity is not None else None
        while occ is not None:
            parts.append((occ, occ.transform2.asArray()))
            occ = occ.assemblyContext
    if parts:
        _computed.append((feature, parts))


def _command_terminated(args):
    if not _computed:
        return
    if args.commandId in UNDO_CMDS:
        _computed.clear()
        return
    # Not from here: the command is still finishing.
    app.fireCustomEvent(EVENT_ID)


def settle():
    """Run the command if a feature's parts aren't where it was built from."""
    if not _computed:
        return
    design = common.design()
    # Another command is running, or a part is dragged but not captured: the
    # features stay listed for the next command.
    if design is None or ui.activeCommand != IDLE_CMD or design.snapshots.hasPendingSnapshot:
        return
    # Those of other designs wait until theirs is active.
    _computed[:] = [c for c in _computed if c[0].isValid and (_elsewhere(c[0], design) or _misplaced(*c))]
    if not all(_elsewhere(feature, design) for feature, _ in _computed):
        ui.commandDefinitions.itemById(CMD_ID).execute()


def _created(args):
    _cmd_handlers.clear()
    args.command.isRepeatable = False
    common.on(_cmd_handlers, args.command.execute, adsk.core.CommandEventHandler, _recompute, 'FTCTools recompute')


def _recompute(args):
    design = common.design()
    done = []   # (feature, positions) already recomputed from
    elsewhere = []
    while _computed:
        feature, parts = _computed.pop(0)
        if not feature.isValid:
            continue
        if _elsewhere(feature, design):
            elsewhere.append((feature, parts))
            continue
        if not _misplaced(feature, parts):
            continue
        positions = [position for _, position in parts]
        if any(f == feature and not any(map(_apart, positions, seen)) for f, seen in done):
            continue  # recomputing didn't change what it sees
        done.append((feature, positions))
        # Writing a parameter, even its own value, recomputes only this
        # feature; its compute lists it here again (used).
        flip = feature.parameters.itemById('flip')
        flip.value = flip.value
    _computed.extend(elsewhere)


def _elsewhere(feature, design):
    return feature.parentComponent.parentDesign != design


def _misplaced(feature, parts):
    return not feature.timelineObject.isRolledBack and _moved(parts)


def _moved(parts):
    return any(occ.isValid and _apart(occ.transform2.asArray(), position) for occ, position in parts)


def _apart(one, two):
    return any(abs(a - b) > 1e-6 for a, b in zip(one, two))
