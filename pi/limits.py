"""Brain v2 motion-safety hard arm table (raw Meccano servo values 0..255).
STATUS: DRAFT, NOT HARDWARE-CHECKED (2026-10-30). Calibrate with wheels off the ground
on Stacey's "go" before motion-safety trusts it.
Sources: design doc 5.2, ~/meccanoid/body/voice/moves.py LIMITS (recal 2026-10-26).
moves.py allowed rs up to 215; v2 caps it at 145 (about 45 deg up, mirrors ls 40).
Nano 'C' probe on 2026-10-30 reported the right elbow (ra1) NOT connected."""
# joint: (nano side, servo index, raw_min, raw_max, raw_rest)
ARMS = {
    "ls": ("l", 0, 40, 175, 175),   # left shoulder: 40 = ~45 up, 175 = down. Never 215.
    "rs": ("r", 0, 10, 145, 10),    # right shoulder: 10 = down, 145 = ~45 up
    "le": ("l", 1, 0, 110, 60),     # left elbow: 90 straight, 0 = 90 fwd
    "re": ("r", 1, 10, 190, 120),   # right elbow: 90 straight, 180 = 90 fwd
}
# Keep both shoulders close to their calibrated down position during travel.
# The compact movement uses small elbow changes within the existing joint limits.
ARM_REST = {joint: spec[4] for joint, spec in ARMS.items()}
ARM_TRAVEL = {"ls": (160, 175), "rs": (10, 25), "le": (45, 75), "re": (105, 135)}
ARM_RAISED = {"ls": 60, "rs": 125}
ARM_TRAVEL_RAISED = {"ls": 160, "rs": 25}


def arms_compact(targets):
    return all(ARM_TRAVEL[joint][0] <= value <= ARM_TRAVEL[joint][1]
               for joint, value in targets.items())


MAX_STEP_DEG = 8          # a single write larger than this is refused
MAX_SPEED_DPS = 60        # 90 for gestures that need it
REST_EASE_S = (1.0, 1.5)  # always a slow ease-down to rest

def clamp(joint, raw):
    _, _, lo, hi, _ = ARMS[joint]
    return max(lo, min(hi, int(raw)))

if __name__ == "__main__":
    print({j: clamp(j, 215) for j in ARMS})
