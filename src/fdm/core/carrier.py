"""A one-piece carrier with four flared journals, outer lip and three top bridges."""

from math import cos, sin, radians

BRIDGE = 1.6
LIP = 1.6
SHAFT = 3.0
WALL = 1.8


def centers(goal):
    pitch = goal["diameter"] * 29 / 110
    return dict(
        sun=(0, 0),
        **{
            "planet" + str(i): (
                pitch * cos(radians(i * 120)),
                pitch * sin(radians(i * 120)),
            )
            for i in range(3)
        },
    )


def gear_height(goal):
    return goal["height"] - BRIDGE - max(0.45, goal["gap"] + 0.05)


def solids(goal, profiles):
    import manifold3d as m

    M = m.Manifold
    height = goal["height"]
    outer = goal["diameter"] / 2
    gap = goal["gap"] + 0.04
    # Move the ramp knee axially to keep the sloped face separation >= requested gap.
    knee = LIP + 0.45 * gap
    depth = gear_height(goal)

    def turned(low, high, z, h, segments):
        cone = M.cylinder(z, low, high, segments)
        return cone + M.cylinder(h - z, high, high, segments).translate((0, 0, z))

    journal = turned(SHAFT + LIP, SHAFT, LIP, height, 96)
    bore = turned(SHAFT + gap + knee, SHAFT + gap, knee, height, 96)
    edge = outer - WALL
    collar = M.cylinder(height, outer, outer, 240) - turned(
        edge - LIP, edge, LIP, height, 240
    )
    rim = turned(edge - gap - knee, edge - gap, knee, depth, 240)
    bodies = {"ring": profiles["ring"].extrude(depth) ^ rim}
    frame = [collar]
    for name, (x, y) in centers(goal).items():
        frame.append(journal.translate((x, y, 0)))
        bodies[name] = profiles[name].extrude(depth) - bore.translate((x, y, 0))
    arm = M.cube((outer - 0.5, 4, BRIDGE)).translate((0, -2, height - BRIDGE))
    frame.extend(arm.rotate((0, 0, angle)) for angle in (0, 120, 240))
    bodies["carrier"] = M.batch_boolean(frame, m.OpType.Add)
    return bodies
