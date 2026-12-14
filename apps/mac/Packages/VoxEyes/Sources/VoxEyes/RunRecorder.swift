import AppKit
import Carbon
import CoreMedia
import Foundation
@preconcurrency import ScreenCaptureKit
import VoxCore

/// The run recorder (PRD §8, ADR-0019): a ScreenCaptureKit stream of the display the run's app is on, written by
/// `RecordingWriter`. VoxOS's own normal windows (Console, Onboarding) are left out; its overlays (target
/// preview, Pulse, cards) stay in, so a replay shows what VoxOS was about to do. Opt-in: the brain asks for it.
///
/// Privacy: frames are dropped (the video goes black, the gap is kept) while secure input is on anywhere on the
/// Mac (a password field has focus) and while the brain has paused the recording (a handoff). Files are 0600.
public final class ScreenRecorder: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    public let runID: String
    public let url: URL
    private let queue = DispatchQueue(label: "voxos.recorder", qos: .userInitiated)
    private let log: Log
    // Everything below is touched on `queue` only.
    private var writer: RecordingWriter?
    private var stream: SCStream?
    private var paused: String?
    private var final: RecordStatus?
    private var failure: String?
    private var display: (id: CGDirectDisplayID, frame: CGRect) = (0, .zero)
    private var excluded: Set<CGWindowID> = []
    private var refresher: Task<Void, Never>?
    private var deadline: Task<Void, Never>?
    private var firstFrameDelayMs: Int64?
    /// For tests and diagnostics: override secure-input detection.
    public var secureInput: @Sendable () -> Bool = { IsSecureEventInputEnabled() }

    public init(runID: String, url: URL, log: Log) {
        self.runID = runID
        self.url = url
        self.log = log.child("recorder")
    }

    // ------------------------------------------------------------------ control
    public func start(bundleID: String?, fps: Int, maxWidth: Int, maxSeconds: Int) async throws {
        guard CGPreflightScreenCaptureAccess() else {
            throw VisionError("record.permission_missing", "Screen Recording permission is needed to record runs")
        }
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        let displayID = Self.displayID(for: bundleID)
        guard let scDisplay = content.displays.first(where: { $0.displayID == displayID }) ?? content.displays.first
        else { throw VisionError("record.no_display", "no display to record") }
        let bounds = CGDisplayBounds(scDisplay.displayID)
        let mode = CGDisplayCopyDisplayMode(scDisplay.displayID)
        let pixelScale = mode.map { CGFloat($0.pixelWidth) / max(CGFloat($0.width), 1) } ?? 2
        var width = Int(bounds.width * pixelScale)
        var height = Int(bounds.height * pixelScale)
        if width > maxWidth {
            height = Int((Double(height) * Double(maxWidth) / Double(width)).rounded())
            width = maxWidth
        }
        let writer = try RecordingWriter(url: url, width: width, height: height, fps: fps)
        Self.protect(url)
        let own = Self.ownNormalWindows(content)
        let filter = SCContentFilter(
            display: scDisplay, excludingWindows: content.windows.filter { own.contains($0.windowID) })
        let config = SCStreamConfiguration()
        config.width = writer.width
        config.height = writer.height
        config.minimumFrameInterval = CMTime(value: 1, timescale: CMTimeScale(max(fps, 1)))
        config.pixelFormat = kCVPixelFormatType_32BGRA
        config.showsCursor = true
        config.queueDepth = 6
        let stream = SCStream(filter: filter, configuration: config, delegate: self)
        try stream.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        queue.sync {
            self.writer = writer
            self.stream = stream
            self.display = (scDisplay.displayID, bounds)
            self.excluded = own
        }
        try await stream.startCapture()
        log.info(
            "record.start",
            [
                "run": runID, "display": "\(scDisplay.displayID)", "size": "\(writer.width)x\(writer.height)",
                "fps": "\(fps)",
            ])
        refresher = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(2))
                await self?.refreshExclusions()
            }
        }
        deadline = Task { [weak self] in
            try? await Task.sleep(for: .seconds(maxSeconds))
            guard !Task.isCancelled, let self else { return }
            self.log.info("record.max_duration", ["run": self.runID])
            _ = await self.stop()
        }
    }

    /// Waits up to `timeout` for the first frame (its time is the video's offset 0).
    public func waitForFirstFrame(timeout: Duration = .seconds(3)) async {
        let end = ContinuousClock.now + timeout
        while ContinuousClock.now < end {
            if queue.sync(execute: { writer?.startedMs != nil || final != nil }) { return }
            try? await Task.sleep(for: .milliseconds(20))
        }
    }

    public func pause(reason: String) {
        queue.sync {
            paused = reason
            writer?.blankNow(pts: RecordingClock.hostNow(), wallMs: RecordingClock.wallNowMs(), reason: reason)
        }
    }

    public func resume() {
        queue.sync {
            paused = nil
            // A secure field may still have focus: the next frame decides; close the pause's gap only if not.
            if !secureInput() { writer?.closeGap(at: RecordingClock.wallNowMs()) }
        }
    }

    /// Stops capturing, finishes the movie and writes its sidecar (`<run>.json`, the final status).
    public func stop() async -> RecordStatus {
        refresher?.cancel()
        deadline?.cancel()
        if let done = queue.sync(execute: { final }) { return done }
        let stream = queue.sync { () -> SCStream? in
            let s = self.stream
            self.stream = nil
            return s
        }
        if let stream { try? await stream.stopCapture() }
        let endPTS = RecordingClock.hostNow()
        let endWall = RecordingClock.wallNowMs()
        guard
            let writer = queue.sync(execute: { () -> RecordingWriter? in
                let w = self.writer
                self.writer = nil
                return w
            })
        else { return queue.sync { final ?? failed(failure ?? "not recording") } }
        // Let frames already queued on `queue` land before finishing.
        queue.sync {}
        let ok = await writer.finish(endPTS: endPTS, endWallMs: endWall)
        let status: RecordStatus
        if ok, let started = writer.startedMs {
            Self.protect(url)
            let bytes = (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int) ?? nil
            let d = queue.sync { display }
            status = RecordStatus(
                bytes: bytes, displayFrame: Rect(cgRect: d.frame), displayID: Int(d.id),
                endedMS: Int(writer.lastMs ?? endWall),
                error: nil, frames: writer.frames, gaps: writer.gaps, height: writer.height, path: url.path,
                runID: runID, startedMS: Int(started), state: .stopped, width: writer.width)
            writeSidecar(status)
        } else {
            status = failed(writer.error ?? failure ?? "no frame was recorded")
            try? FileManager.default.removeItem(at: url)
        }
        queue.sync { final = status }
        log.info(
            "record.stop",
            [
                "run": runID, "state": status.state.rawValue, "frames": "\(writer.frames)",
                "dropped": "\(writer.dropped)", "gaps": "\(writer.gaps.count)",
                "first_frame_delay_ms": "\(queue.sync { firstFrameDelayMs ?? -1 })",
            ])
        return status
    }

    /// What the recording is doing now (reply to start / pause / resume).
    public func status() -> RecordStatus {
        queue.sync {
            if let final { return final }
            if let failure { return failed(failure) }
            let d = display
            return RecordStatus(
                bytes: nil, displayFrame: Rect(cgRect: d.frame), displayID: Int(d.id), endedMS: nil, error: nil,
                frames: writer?.frames, gaps: writer?.gaps, height: writer?.height, path: url.path, runID: runID,
                startedMS: writer?.startedMs.map(Int.init), state: paused == nil ? .recording : .paused,
                width: writer?.width)
        }
    }

    // ------------------------------------------------------------------ frames (on `queue`)
    public func stream(
        _ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType
    ) {
        guard type == .screen, sampleBuffer.isValid, let writer, let pixels = sampleBuffer.imageBuffer else { return }
        guard
            let attachments = CMSampleBufferGetSampleAttachmentsArray(sampleBuffer, createIfNecessary: false)
                as? [[SCStreamFrameInfo: Any]],
            let raw = attachments.first?[.status] as? Int, SCFrameStatus(rawValue: raw) == .complete
        else { return }
        let pts = sampleBuffer.presentationTimeStamp
        let now = RecordingClock.hostNow()
        let wall = RecordingClock.wallMs(pts: pts, hostNow: now, wallNowMs: RecordingClock.wallNowMs())
        if writer.startedMs == nil {
            firstFrameDelayMs = Int64((CMTimeGetSeconds(CMTimeSubtract(now, pts)) * 1000).rounded())
        }
        let blank = paused ?? (secureInput() ? "secure_input" : nil)
        writer.append(pixels, pts: pts, wallMs: wall, blank: blank)
    }

    public func stream(_ stream: SCStream, didStopWithError error: any Error) {
        queue.async { self.failure = "capture stopped: \(error.localizedDescription)" }
        log.warning("record.stream_stopped", ["run": runID, "error": "\(error)"])
    }

    // ------------------------------------------------------------------ helpers
    private func failed(_ message: String) -> RecordStatus {
        RecordStatus(
            bytes: nil, displayFrame: nil, displayID: nil, endedMS: nil, error: message, frames: nil, gaps: nil,
            height: nil, path: url.path, runID: runID, startedMS: nil, state: .failed, width: nil)
    }

    private func writeSidecar(_ status: RecordStatus) {
        let side = RecordingPath.sidecar(for: url)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .prettyPrinted]
        guard let data = try? encoder.encode(status) else { return }
        FileManager.default.createFile(atPath: side.path, contents: data, attributes: [.posixPermissions: 0o600])
    }

    private func refreshExclusions() async {
        guard let content = try? await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        else { return }
        let own = Self.ownNormalWindows(content)
        let (stream, current, displayID) = queue.sync { (self.stream, excluded, display.id) }
        guard let stream, own != current,
            let scDisplay = content.displays.first(where: { $0.displayID == displayID })
        else { return }
        let filter = SCContentFilter(
            display: scDisplay, excludingWindows: content.windows.filter { own.contains($0.windowID) })
        do {
            try await stream.updateContentFilter(filter)
            queue.sync { excluded = own }
        } catch {
            log.warning("record.filter_failed", ["error": "\(error)"])
        }
    }

    /// VoxOS's own standard windows (layer 0: Console, Onboarding, review). Overlays sit above layer 0.
    static func ownNormalWindows(_ content: SCShareableContent) -> Set<CGWindowID> {
        let pid = ProcessInfo.processInfo.processIdentifier
        return Set(
            content.windows.filter { $0.owningApplication?.processID == pid && $0.windowLayer == 0 }.map(\.windowID))
    }

    /// The display showing the app's front window; the main display otherwise.
    static func displayID(for bundleID: String?) -> CGDirectDisplayID {
        if let bundleID,
            let app = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).first(where: {
                !$0.isTerminated
            }),
            let front = WindowVision.frontWindow(pid: app.processIdentifier)
        {
            var id: CGDirectDisplayID = 0
            var count: UInt32 = 0
            let center = CGPoint(x: front.frame.midX, y: front.frame.midY)
            if CGGetDisplaysWithPoint(center, 1, &id, &count) == .success, count > 0 { return id }
        }
        return CGMainDisplayID()
    }

    static func protect(_ url: URL) {
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
    }
}

/// Answers the brain's `record.control` with `record.status` (ADR-0019). One recording per run id; every
/// recording still going when the brain goes away is finished properly.
public actor RecorderResponder {
    private var recorders: [String: ScreenRecorder] = [:]
    private let log: Log

    public init(log: Log) { self.log = log.child("recorder") }

    public func run(client: IPCClient, messages: AsyncStream<Envelope>) async {
        for await envelope in messages where envelope.messageType == .recordControl {
            let reply = await handle(envelope)
            do { try await client.send(reply) } catch { log.warning("record.reply_failed", ["error": "\(error)"]) }
        }
        await stopAll()
    }

    public func stopAll() async {
        for (_, r) in recorders { _ = await r.stop() }
        recorders.removeAll()
    }

    public func handle(_ envelope: Envelope) async -> Envelope {
        do {
            let req = try envelope.decodePayload(as: RecordControl.self)
            let status = await apply(req)
            return try Envelope.make(.recordStatus, payload: status, replyTo: envelope.id, taskID: envelope.taskID)
        } catch {
            return PerceptionResponder.errorReply(code: "record.bad_request", message: "\(error)", to: envelope)
        }
    }

    func apply(_ req: RecordControl) async -> RecordStatus {
        func failed(_ msg: String, path: String? = nil) -> RecordStatus {
            RecordStatus(
                bytes: nil, displayFrame: nil, displayID: nil, endedMS: nil, error: msg, frames: nil, gaps: nil,
                height: nil, path: path, runID: req.runID, startedMS: nil, state: .failed, width: nil)
        }
        switch req.action {
        case .start:
            if let r = recorders[req.runID] { return r.status() }
            guard let path = req.path, let url = RecordingPath.validate(path) else {
                return failed("refused path: a new .mov inside a 'recordings' folder is required", path: req.path)
            }
            try? FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true,
                attributes: [.posixPermissions: 0o700])
            let r = ScreenRecorder(runID: req.runID, url: url, log: log)
            do {
                try await r.start(
                    bundleID: req.bundleID, fps: req.fps ?? 10, maxWidth: req.maxWidth ?? 1920,
                    maxSeconds: req.maxSeconds ?? 3600)
            } catch let e as VisionError {
                return failed(e.message, path: path)
            } catch {
                return failed("\(error.localizedDescription)", path: path)
            }
            recorders[req.runID] = r
            await r.waitForFirstFrame()
            return r.status()
        case .stop:
            guard let r = recorders.removeValue(forKey: req.runID) else { return failed("not recording") }
            return await r.stop()
        case .pause:
            guard let r = recorders[req.runID] else { return failed("not recording") }
            r.pause(reason: req.reason ?? "paused")
            return r.status()
        case .resume:
            guard let r = recorders[req.runID] else { return failed("not recording") }
            r.resume()
            return r.status()
        }
    }
}
