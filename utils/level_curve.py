"""Courbe RYUKAI : premier palier à 100 XP, puis coût croissant de 12 %."""
from bisect import bisect_right

MAX_XP = 2**63 - 1


def _thresholds():
    totals = [0]
    cost = 100
    while totals[-1] <= MAX_XP:
        totals.append(totals[-1] + cost)
        cost = (cost * 112 + 50) // 100
    return tuple(totals)


THRESHOLDS = _thresholds()


def level_from_xp(total):
    return bisect_right(THRESHOLDS, total) - 1


def progress_at_import(total, level):
    # Une formule personnalisée de DraftBot peut donner un autre niveau.
    if level == level_from_xp(total):
        return total - THRESHOLDS[level]
    return 0


def advance(level, progress, award):
    progress += award
    while level + 1 < len(THRESHOLDS):
        cost = THRESHOLDS[level + 1] - THRESHOLDS[level]
        if progress < cost:
            break
        progress -= cost
        level += 1
    return level, progress
