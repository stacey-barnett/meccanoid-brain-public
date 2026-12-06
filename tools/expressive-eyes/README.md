# Meccanoid expressive eyes preview

Open `index.html` from this folder in a browser. The preview runs from embedded fixtures and works offline. Choose an expression, activity, intensity, and gaze. You can point at the display or use the gaze sliders. Blink is available on demand, and Play demo cycles through the built-in expression states. Expire fixture demonstrates the neutral fallback. Resume fixtures restores the stream.

The adapter consumes the existing Cognitive Core version-1 expression fields and converts server expiry to a local monotonic deadline. Unknown gaze axes center independently. The preview rejects invalid motion data, future observations beyond the clock tolerance, and unsupported versions. Reduced-motion preferences disable automatic blinks and gaze interpolation by default. The preview makes no calls to Brain, Home Assistant, or robot services.

Run `node --test tools/expressive-eyes/eyes.test.js` from the repository root. The first follow-up, if approved, is a read-only adapter to Brain's expression endpoint on a local display. Verify interval, clock, and disconnect behavior there before proposing display hardware. [Brain interface](../../docs/devices/mac.md#brain-interfaces) · [Body plans](../../docs/devices/pi5.md#expressive-eyes)
