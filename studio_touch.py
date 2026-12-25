"""Translate LCD coordinates to Qembian's digitiser before QMP dispatch."""


class Digitiser:
    def __init__(self, model):
        self.rm356 = model.partition("@")[0] == "nokia-5800-rm356"
        self.pressed = self.reverse = False

    def events(self, positionX, positionY, down, regs):
        # The RM-356 ADC uses a fixed 270 degree mounting transform. When
        # the display controller turns the buffer by 270 too, the native
        # landscape surface receives both inversions. The desktop already
        # mapped the skin to the panel, independently of this hardware turn.
        # Latch the orientation at touch-down for the full gesture.
        if not self.pressed:
            self.reverse = bool(self.rm356 and regs and len(regs) > 4 and (regs[4] & 3) == 3)
        if self.reverse:
            positionX, positionY = 32767 - positionX, 32767 - positionY
        events = [
            {"type": "abs", "data": {"axis": "x", "value": positionX}},
            {"type": "abs", "data": {"axis": "y", "value": positionY}},
        ]
        if down != self.pressed:
            events.append({"type": "btn", "data": {"down": down, "button": "left"}})
        self.pressed = down
        return events
