"""Chinese 1080p HUD. Keep reward recognition independent of the character's soul multiplier."""
from collections import deque
from dataclasses import dataclass


# Original calibrations use this exact ROI. Allow extra digits to its left in a live frame.
SOUL_BOX = (1722, 930, 1859, 971)
WIDE_BOX = (1642, 930, 1859, 971)
PAD = SOUL_BOX[0] - WIDE_BOX[0]
# The centre message fades in ~3 samples after the award at 12 fps.
BANNER_LEAD = 4
# At the recorder's 12 Hz the wallet can take over two seconds to settle.
RETRIEVAL_SETTLE_FRAMES = 36
BANNER_TAIL_FRAMES = 6
# Vertical strokes of SOULS RETRIEVED in the 250-column projection, away from the glow.
STEMS = [18, 32, 41, 52, 61, 99, 117, 138, 152, 170, 180, 216, 233, 245]
GAPS_LEFT = [x - 4 for x in STEMS]
GAPS_RIGHT = [x + 4 for x in STEMS]
# Column sums of the 7 Chinese characters in 取回失去的灵魂, excluding
# the key/button icon. The interaction disappears before the large banner.
PROMPT = (11, 12, 11, 48, 25, 57, 34, 42, 21, 4, 2, 61, 30, 32, 43, 29, 31, 3, 3, 16,
          38, 41, 35, 29, 12, 2, 4, 12, 26, 52, 18, 31, 14, 3, 3, 48, 34, 28, 42, 23,
          36, 2, 4, 12, 41, 42, 32, 54, 8, 4, 11, 32, 26, 44, 60, 35, 28, 9)

# Ten 10x16 binary digit masks derived from the HUD, not particular reward amounts.
# Used for balance progress and to distinguish overlapping rewards.
DIGITS = bytes.fromhex(
    "3e18441b02c0e0380e0380e0380f03c0906610f8061f8fe0781e0781e0781e0781e0781e0781e3ff"
    "3f186c0c0300c020181c0c0603018040301ffffe3f184c1a0601804070780100600c0380b06618f8"
    "0100c070140d024110442118443bff010040381f3f9fe40100401787310600c0300c0380f06618f8"
    "1f08461100c0300de384c1b02c0f0340986618787ffff8080403008060100c0300c0301806018060"
    "3f18640b03c09863f07827906c0e03c0f03618fc3e184c1b03c0f03c0f0361cfb00c0300906630f8"
)


def retrieval_banner(frame, cv):
    # Check the lettering, not the green particles, a blue scene, or the soul total.
    strip = cv.resize(frame[510:570, 460:1460], (250, 1), interpolation=cv.INTER_AREA)[0]
    light = strip[:, :2].astype("int16")
    contrast = 2 * light[STEMS] - light[GAPS_LEFT] - light[GAPS_RIGHT]
    return int((contrast.min(axis=1) >= 40).sum()) >= 10


class SoulHUD:
    def __init__(self, cv, np):
        self.cv, self.np = cv, np
        self.kernel = np.ones((3, 3), np.uint8)
        self.prompt = np.array([PROMPT], np.uint8)
        cross = np.zeros((15, 15), np.uint8)
        cross[7, 1:14] = cross[1:14, 7] = 255
        self.cross = cross
        self.digits = np.unpackbits(np.frombuffer(DIGITS, np.uint8)).reshape(10, 16, 10)

    def strokes(self, frame):
        x, y, right, bottom = WIDE_BOX
        gray = self.cv.cvtColor(frame[y:bottom, x:right], self.cv.COLOR_BGR2GRAY)
        return self.cv.morphologyEx(gray, self.cv.MORPH_TOPHAT, self.kernel)

    def retrieval_prompt(self, frame):
        cv = self.cv
        gray = cv.cvtColor(frame[922:945, 890:1064], cv.COLOR_BGR2GRAY)
        ink = cv.morphologyEx(gray, cv.MORPH_TOPHAT, self.kernel)
        cols = cv.resize(ink, (len(PROMPT), 1), interpolation=cv.INTER_AREA)
        return cols.max() >= 15 and cv.matchTemplate(cols, self.prompt, cv.TM_CCOEFF_NORMED)[0, 0] >= .88

    def award(self, ink):
        """Locate the small plus followed by a right-aligned row of digit strokes."""
        cv = self.cv
        scores = cv.matchTemplate(ink[18:39, :PAD + 79], self.cross, cv.TM_CCOEFF_NORMED)
        _, score, _, (left, top) = cv.minMaxLoc(scores)
        if score < .75:
            return False
        x, y = left + 7, top + 25
        span = PAD + 85 - x
        digits = round(span / 16)
        if not (1 <= digits <= 9 and abs(span - 16 * digits) <= 6 and abs(y - 28) <= 2):
            return False
        light = cv.mean(ink[y - 7:y + 8, x - 7:x + 8], mask=self.cross)[0]
        if light < 15:
            return False
        # At this HUD scale there are about 16 pixels per digit. Require ink in
        # both halves of every cell and reject solid bars or stray pluses.
        area = ink[y - 12:y + 8, x + 7:x + 7 + 16 * digits]
        strokes = (area >= max(10, light * .32)).reshape(20, digits, 16)
        sizes = strokes.sum(axis=(0, 2))
        height = strokes.any(axis=2).sum(axis=0)
        width = strokes.any(axis=0).sum(axis=1)
        valid = ((sizes >= 15) & (sizes <= 175) & (height >= 12) & (width >= 3)
                 & strokes[:6].any(axis=(0, 2)) & strokes[-6:].any(axis=(0, 2)))
        return (WIDE_BOX[0] + x + 7, digits) if valid.all() else None

    def _number(self, gray, level, expected):
        """Reject incomplete/ambiguous glyphs. Never use partial readings as proof."""
        cv, np = self.cv, self.np
        pixels = cv.inRange(gray, level, 255)
        edges = np.flatnonzero(np.diff(np.r_[0, pixels.any(axis=0), 0])).reshape(-1, 2)
        parts = [(x, end) for x, end in edges if end - x >= 3]
        if not 1 <= len(parts) <= 9 or (expected is not None and len(parts) != expected):
            return None
        if (gray.shape[1] - parts[-1][1] > 16
                or any(not 11 <= b[0] - a[0] <= 19 for a, b in zip(parts, parts[1:]))):
            return None
        number = 0
        for x, end in parts:
            section = pixels[:, x:end]
            ys = np.flatnonzero(section.any(axis=1))
            if not (6 <= end - x <= 15 and 14 <= 1 + ys[-1] - ys[0] <= 22):
                return None
            glyph = cv.resize(section[ys[0]:ys[-1]+1], (10, 16), interpolation=cv.INTER_AREA)
            errors = np.count_nonzero((glyph > 105) != self.digits, axis=(1, 2))
            top, other = errors.argsort()[:2]
            if end - x == 6 and top != 1:
                return None
            if errors[top] > 25 or errors[other] - errors[top] < 7:
                return None
            if not number and top == 0 and len(parts) > 1:
                return None
            number = 10 * number + int(top)
        return number

    def read(self, image, expected=None):
        gray = self.cv.cvtColor(image, self.cv.COLOR_BGR2GRAY)
        values = {self._number(gray, t, expected) for t in (75, 95, 115)}
        values.discard(None)
        return values.pop() if len(values) == 1 else None

    def balance(self, frame):
        return self.read(frame[978:1001, 1657:1811])

    def gain(self, frame, location):
        if not isinstance(location, tuple):
            return None
        left, digits = location
        return self.read(frame[944:968, left:1822], digits)


def _consensus(values):
    readings = [n for n in values if n is not None]
    if len(readings) >= 2 and len(set(readings)) == 1:
        return readings[0]
    return None


@dataclass
class MixedAward:
    """A possible kill hidden under a retrieval. Do not retain full-size frames."""
    stamp: float
    start: int
    credited: int
    onset: int
    matched: int = 0

    def confirmed(self, hud, frame):
        self.matched = self.matched + 1 if hud.balance(frame) == self.credited else 0
        return self.matched >= 3


@dataclass
class CompactAwards:
    """Read-only reference stream. Its reused canvas has no centre HUD or wallet."""
    frames: object
    retrievals: tuple
    soul_growth: bool = False

    def __iter__(self):
        return iter(self.frames)


class WalletGrowth:
    """One round, one bit of evidence. Never estimate the number of kills from souls."""

    def __init__(self):
        self.confirmed = False
        self.direct = False
        self.quiet_until = -1
        self._clear()

    def _clear(self):
        self.base = self.last = None
        self.same = self.rising = 0

    def observe(self, index, hud, frame, *, retrieval, banner):
        if self.confirmed or self.direct:
            return
        # A recovery can pay long after the interaction disappears. Never compare
        # opposite sides of that operation, even when only one prompt survived.
        if retrieval or banner:
            self._clear()
            hold = RETRIEVAL_SETTLE_FRAMES if retrieval else BANNER_TAIL_FRAMES
            self.quiet_until = max(self.quiet_until, index + hold)
            return
        if index <= self.quiet_until:
            return
        value = hud.balance(frame)
        if value is None:
            self.last = None
            self.same = self.rising = 0
            return
        self.same = self.same + 1 if self.last == value else 1
        if self.base is None:
            if self.same >= 3:
                self.base = value
        elif value > self.base:
            # Two identical readings or three rising counter steps. Keep proof
            # even if the player dies before the counter stops rolling.
            self.rising = self.rising + 1 if self.last is not None and value > self.last else 1
            self.confirmed = self.same >= 2 or self.rising >= 3
        else:
            # Never lower the baseline on a dip, fade, death or respawn.
            self.rising = 0
        self.last = value


def confirmed_awards(frames, detect, hud, *, known_retrievals=None, export_retrievals=None, wallet=None):
    """Merge template and shape hits before debouncing. Only hold a few frames
    around a candidate. Preserve its original instant for pickup attribution.
    """
    active = False
    hits = gaps = 0
    last_banner = onset = last_prompt = -100
    pending = deque()
    previous_gain = previous_credit = overlap = None
    for i, (stamp, frame) in enumerate(frames):
        if known_retrievals is not None:
            if i in known_retrievals:
                onset = i
        else:
            prompt = hud.retrieval_prompt(frame)
            banner = retrieval_banner(frame, hud.cv)
            banner_start = banner and i - last_banner > BANNER_LEAD
            if wallet is not None:
                interaction_ended = not prompt and i == last_prompt + 1
                wallet.observe(i, hud, frame, retrieval=banner_start or interaction_ended, banner=banner)
            if prompt:
                last_prompt = i
            if banner:
                if banner_start:
                    onset = i
                    if export_retrievals is not None:
                        export_retrievals.add(i)
                last_banner = i
        location = detect(frame)
        if location:
            hits += 1
            gaps = 0
        else:
            hits = 0
            gaps += 1
            if gaps >= 3:
                active = False
        if hits == 2 and not active:
            active = True
            overlap = None  # A subsequent award makes a balance comparison unsafe.
            pending.append((stamp, frame, location))
            continue
        if pending:
            pending.append((stamp, frame, location))
            if len(pending) <= BANNER_LEAD:
                continue
            start = i - BANNER_LEAD
            # A prompt that stays on screen just means the player is nearby.
            # Only a disappearance at the moment of payment is a fallback veto.
            if onset < start - BANNER_LEAD and start - BANNER_LEAD <= last_prompt <= start + 1:
                onset = start
                if export_retrievals is not None:
                    export_retrievals.add(onset)
            retrieval = onset >= start - BANNER_LEAD
            gain = before = None
            if known_retrievals is None:
                gain = _consensus(hud.gain(f, loc) for _, f, loc in pending)
                if gain:
                    before = _consensus(hud.balance(f) for _, f, _ in pending)
            if not retrieval:
                if wallet is not None:
                    wallet.direct = True
                previous_gain = gain
                previous_credit = before + gain if before is not None else None
            elif previous_credit is not None and before == previous_credit:
                # The previous kill must already be in the wallet. Otherwise its
                # delayed payment could masquerade as a second, simultaneous kill.
                overlap = MixedAward(pending[0][0], start, before + gain + previous_gain, onset)
            if retrieval:
                previous_gain = previous_credit = None
            for j, (time, saved, _) in enumerate(pending):
                yield time, saved, j == 0 and not retrieval
            pending.clear()
            continue
        event = False
        if overlap:
            age = i - overlap.start
            if age > 40:
                overlap = None
            elif age >= 20 and overlap.confirmed(hud, frame):
                if export_retrievals is not None:
                    export_retrievals.discard(overlap.onset)
                event, overlap = overlap, None
        yield stamp, frame, event
    if pending:
        start = i - len(pending) + 1
        # A manual stop or death may cut the clip just before the banner.
        confirmed = max(onset, last_prompt) < start - BANNER_LEAD
        if not confirmed and export_retrievals is not None and onset < start - BANNER_LEAD:
            export_retrievals.add(start)
        for j, (stamp, frame, _) in enumerate(pending):
            yield stamp, frame, j == 0 and confirmed
