import AppKit
import QuartzCore
import VoxCore

/// The Pulse (PRD §11.2): one ~12 px dot beside the cursor that always says what VoxOS is doing.
/// Built from Core Animation layers so its animations run in the render server, not on our CPU
/// (PRD §14: < 2 % CPU idle). Reduce Motion: every state is drawn still.
///
/// idle: graphite dot, breathes (3.2 s) · listening: Ion core, ring follows the voice level · planning: Ion arc
/// spins (1 s) · acting: Ember core with glow · needs you: Amber double pulse · done: green check ·
/// stopped: red square, instantly.
@MainActor
public final class PulseView: NSView {
    public static let size: CGFloat = 44
    public private(set) var pulse: PulseState = .idle
    private let glow = CAShapeLayer()
    private let core = CAShapeLayer()
    private let ring = CAShapeLayer()
    private let ring2 = CAShapeLayer()
    private let arc = CAShapeLayer()
    private let glyph = CAShapeLayer()
    private var reduceMotion: Bool

    public init(reduceMotion: Bool = Motion.reduceMotion) {
        self.reduceMotion = reduceMotion
        super.init(frame: NSRect(x: 0, y: 0, width: Self.size, height: Self.size))
        wantsLayer = true
        layer?.masksToBounds = false
        let c = CGPoint(x: Self.size / 2, y: Self.size / 2)
        for l in [glow, ring, ring2, arc, core, glyph] {
            l.frame = bounds
            l.contentsScale = NSScreen.main?.backingScaleFactor ?? 2
            layer?.addSublayer(l)
        }
        func circle(_ r: CGFloat) -> CGPath {
            CGPath(ellipseIn: CGRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r), transform: nil)
        }
        glow.path = circle(7)
        glow.shadowRadius = 7
        glow.shadowOpacity = 0.9
        glow.shadowOffset = .zero
        core.path = circle(6)
        for r in [ring, ring2] {
            r.path = circle(11)
            r.fillColor = nil
            r.lineWidth = 1.5
        }
        arc.path = circle(11)
        arc.fillColor = nil
        arc.lineWidth = 2
        arc.lineCap = .round
        arc.strokeStart = 0
        arc.strokeEnd = 0.28
        glyph.fillColor = nil
        glyph.lineWidth = 2
        glyph.lineCap = .round
        glyph.lineJoin = .round
        setAccessibilityElement(true)
        setAccessibilityRole(.image)
        set(.idle, force: true)
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    public func setReduceMotion(_ on: Bool) {
        guard on != reduceMotion else { return }
        reduceMotion = on
        set(pulse, force: true)
    }

    /// Ring size while listening (0…1 voice level).
    public func setLevel(_ level: Double) {
        guard pulse == .listening else { return }
        CATransaction.begin()
        CATransaction.setAnimationDuration(reduceMotion ? 0 : 0.08)
        let s = 0.75 + 0.6 * level
        ring.transform = CATransform3DMakeScale(s, s, 1)
        ring.opacity = Float(0.35 + 0.65 * level)
        CATransaction.commit()
    }

    public func set(_ state: PulseState, force: Bool = false) {
        guard force || state != pulse else { return }
        pulse = state
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        for l in [glow, core, ring, ring2, arc, glyph] {
            l.removeAllAnimations()
            l.opacity = 0
            l.transform = CATransform3DIdentity
        }
        let c = CGPoint(x: Self.size / 2, y: Self.size / 2)
        switch state {
        case .idle:
            core.fillColor = NSColor(hex: 0x2A2E36).cgColor
            core.opacity = 1
            ring.path = CGPath(
                ellipseIn: CGRect(x: c.x - 6.75, y: c.y - 6.75, width: 13.5, height: 13.5), transform: nil)
            ring.strokeColor = Theme.NS.text.withAlphaComponent(0.45).cgColor
            ring.opacity = 1
            if !reduceMotion { breathe(core) }
        case .listening:
            ring.path = Self.circle(c, 11)
            core.fillColor = Theme.NS.ion.cgColor
            core.opacity = 1
            ring.strokeColor = Theme.NS.ion.cgColor
            ring.opacity = 0.6
            ring.transform = CATransform3DMakeScale(0.85, 0.85, 1)
            glow.fillColor = Theme.NS.ion.cgColor
            glow.shadowColor = Theme.NS.ion.cgColor
            glow.opacity = 0.5
        case .planning:
            core.fillColor = Theme.NS.ion.cgColor
            core.opacity = 1
            arc.strokeColor = Theme.NS.ion.cgColor
            arc.opacity = 1
            if !reduceMotion { spin(arc) } else { arc.strokeEnd = 0.6 }
        case .acting:
            core.fillColor = Theme.NS.ember.cgColor
            core.opacity = 1
            glow.fillColor = Theme.NS.ember.cgColor
            glow.shadowColor = Theme.NS.ember.cgColor
            glow.opacity = 0.9
        case .needsYou:
            ring.path = Self.circle(c, 11)
            core.fillColor = Theme.NS.amber.cgColor
            core.opacity = 1
            for r in [ring, ring2] {
                r.strokeColor = Theme.NS.amber.cgColor
                r.opacity = 0.9
            }
            if !reduceMotion {
                ping(ring, delay: 0)
                ping(ring2, delay: 0.7)
            } else {
                ring2.opacity = 0
            }
        case .done:
            core.path = Self.circle(c, 8)
            core.fillColor = Theme.NS.verified.cgColor
            core.opacity = 1
            let p = CGMutablePath()
            p.move(to: CGPoint(x: c.x - 3.5, y: c.y + 0.2))
            p.addLine(to: CGPoint(x: c.x - 1, y: c.y - 2.5))
            p.addLine(to: CGPoint(x: c.x + 3.8, y: c.y + 2.8))
            glyph.path = p
            glyph.strokeColor = Theme.NS.graphite.cgColor
            glyph.opacity = 1
        case .stopped:
            core.path = CGPath(
                roundedRect: CGRect(x: c.x - 6, y: c.y - 6, width: 12, height: 12), cornerWidth: 2.5,
                cornerHeight: 2.5, transform: nil)
            core.fillColor = Theme.NS.stop.cgColor
            core.opacity = 1
        }
        if state != .done && state != .stopped { core.path = Self.circle(c, 6) }
        CATransaction.commit()
        setAccessibilityLabel(Self.accessibilityText(state))
    }

    public static func accessibilityText(_ s: PulseState) -> String {
        switch s {
        case .idle: "VoxOS is ready"
        case .listening: "VoxOS is listening"
        case .planning: "VoxOS is planning"
        case .acting: "VoxOS is acting on the screen"
        case .needsYou: "VoxOS needs you"
        case .done: "VoxOS finished: verified"
        case .stopped: "VoxOS stopped"
        }
    }

    private static func circle(_ c: CGPoint, _ r: CGFloat) -> CGPath {
        CGPath(ellipseIn: CGRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r), transform: nil)
    }

    private func breathe(_ l: CALayer) {
        let a = CABasicAnimation(keyPath: "opacity")
        a.fromValue = 0.55
        a.toValue = 1
        a.duration = 1.6
        a.autoreverses = true
        a.repeatCount = .infinity
        a.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
        l.add(a, forKey: "breathe")
    }

    private func spin(_ l: CALayer) {
        l.anchorPoint = CGPoint(x: 0.5, y: 0.5)
        l.frame = bounds
        let a = CABasicAnimation(keyPath: "transform.rotation.z")
        a.fromValue = 0
        a.toValue = -2 * Double.pi
        a.duration = 1
        a.repeatCount = .infinity
        l.add(a, forKey: "spin")
    }

    private func ping(_ l: CALayer, delay: CFTimeInterval) {
        let scale = CABasicAnimation(keyPath: "transform.scale")
        scale.fromValue = 0.6
        scale.toValue = 1.6
        let fade = CABasicAnimation(keyPath: "opacity")
        fade.fromValue = 0.9
        fade.toValue = 0
        let g = CAAnimationGroup()
        g.animations = [scale, fade]
        g.duration = 1.4
        g.beginTime = CACurrentMediaTime() + delay
        g.repeatCount = .infinity
        g.timingFunction = CAMediaTimingFunction(name: .easeOut)
        g.fillMode = .backwards
        l.add(g, forKey: "ping")
    }

    /// The layer whose animation shows the current state (for the frame-rate probe).
    var animatedLayer: CALayer? {
        switch pulse {
        case .idle: core
        case .planning: arc
        case .needsYou: ring
        default: nil
        }
    }
}

/// Measures how often the Pulse's running animation actually changes on screen: one sample per display
/// refresh (display link), counting frames whose presentation value moved. 60 on a 60 Hz display means the
/// animation renders every frame (PRD Phase 4 gate: 60 fps Pulse).
@MainActor
public final class FrameProbe: NSObject {
    private var link: CADisplayLink?
    private var last: String?
    private var frames = 0
    private var changed = 0
    private weak var layerToWatch: CALayer?
    private var started: CFTimeInterval = 0

    public struct Result: Codable, Sendable {
        public let seconds: Double
        public let displayFrames: Int
        public let changedFrames: Int
        public var displayHz: Double { Double(displayFrames) / max(seconds, 0.001) }
        public var animationFps: Double { Double(changedFrames) / max(seconds, 0.001) }
    }

    public func measure(_ view: PulseView, seconds: Double) async -> Result? {
        guard let layer = view.animatedLayer else { return nil }
        layerToWatch = layer
        frames = 0
        changed = 0
        last = nil
        let link = view.displayLink(target: self, selector: #selector(step(_:)))
        link.add(to: .main, forMode: .common)
        self.link = link
        started = CACurrentMediaTime()
        try? await Task.sleep(for: .seconds(seconds))
        link.invalidate()
        self.link = nil
        let elapsed = CACurrentMediaTime() - started
        return Result(seconds: elapsed, displayFrames: frames, changedFrames: changed)
    }

    @objc private func step(_ link: CADisplayLink) {
        frames += 1
        guard let p = layerToWatch?.presentation() else { return }
        let v =
            "\(p.opacity)|\(p.value(forKeyPath: "transform.rotation.z") ?? 0)|\(p.value(forKeyPath: "transform.scale") ?? 0)"
        if v != last { changed += 1 }
        last = v
    }
}

/// The panel that carries the Pulse beside the cursor. Follows the pointer from mouse-move events (no timer),
/// never takes clicks or focus.
@MainActor
public final class PulseOverlay {
    public let view = PulseView()
    let panel = OverlayPanel(interactive: false, level: .screenSaver)
    private var monitors: [Any] = []
    /// Offset of the dot's centre from the pointer, so it sits below-right of the cursor's tip.
    public var offset = CGPoint(x: 22, y: -26)

    public init() {
        panel.setContentSize(NSSize(width: PulseView.size, height: PulseView.size))
        panel.contentView = view
        panel.setAccessibilityElement(false)
    }

    public func start() {
        guard monitors.isEmpty else { return }
        let mask: NSEvent.EventTypeMask = [.mouseMoved, .leftMouseDragged, .rightMouseDragged]
        if let g = NSEvent.addGlobalMonitorForEvents(
            matching: mask,
            handler: { [weak self] _ in
                MainActor.assumeIsolated { self?.follow() }
            })
        {
            monitors.append(g)
        }
        if let l = NSEvent.addLocalMonitorForEvents(
            matching: mask,
            handler: { [weak self] e in
                MainActor.assumeIsolated { self?.follow() }
                return e
            })
        {
            monitors.append(l)
        }
        follow()
    }

    public func stop() {
        for m in monitors { NSEvent.removeMonitor(m) }
        monitors.removeAll()
    }

    public var isVisible: Bool { panel.isVisible }

    public func show(_ visible: Bool) {
        if visible {
            follow()
            panel.present()
        } else {
            panel.dismiss()
        }
    }

    /// The dot's centre, AppKit global coordinates (the target preview's trail starts here).
    public var center: CGPoint {
        let m = NSEvent.mouseLocation
        return CGPoint(x: m.x + offset.x, y: m.y + offset.y)
    }

    private func follow() {
        let c = center
        panel.setFrameOrigin(NSPoint(x: c.x - PulseView.size / 2, y: c.y - PulseView.size / 2))
    }
}
