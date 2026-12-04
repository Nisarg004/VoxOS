import Foundation
import XCTest

@testable import VoxEar

final class AudioMathTests: XCTestCase {
    func testChunkerSplitsAndFlushes() {
        var c = PCMChunker(chunkBytes: 4)
        XCTAssertEqual(c.push(Data([1, 2, 3])).count, 0)
        let out = c.push(Data([4, 5, 6, 7, 8, 9]))
        XCTAssertEqual(out, [Data([1, 2, 3, 4]), Data([5, 6, 7, 8])])
        XCTAssertEqual(c.flush(), Data([9]))
        XCTAssertNil(c.flush())
    }

    private func frame(_ amplitude: Double, _ n: Int = 320) -> ArraySlice<Int16> {
        ArraySlice((0..<n).map { i in Int16(amplitude * 32767 * sin(Double(i) * 0.3)) })
    }

    func testVADStartsOnSpeechAndEndsAfterSilence() {
        var vad = EnergyVAD()
        for _ in 0..<50 { XCTAssertNil(vad.feed(frame(0.001))) }  // learn a quiet floor
        var events: [EnergyVAD.Event] = []
        for _ in 0..<10 { if let e = vad.feed(frame(0.3)) { events.append(e) } }
        XCTAssertEqual(events, [.speechStart])
        for _ in 0..<20 { if let e = vad.feed(frame(0.001)) { events.append(e) } }
        XCTAssertEqual(events, [.speechStart, .speechEnd])
    }

    func testVADIgnoresAShortClick() {
        var vad = EnergyVAD()
        for _ in 0..<50 { _ = vad.feed(frame(0.001)) }
        XCTAssertNil(vad.feed(frame(0.5)))  // one 20 ms frame is not speech
        XCTAssertNil(vad.feed(frame(0.001)))
        XCTAssertFalse(vad.inSpeech)
    }

    func testWavRoundTripDuration() {
        let pcm = Data(count: 32_000)  // 1 s at 16 kHz mono PCM16
        let wav = WAV.make(pcm16: pcm, sampleRate: 16_000)
        XCTAssertEqual(wav.count, 44 + 32_000)
        XCTAssertEqual(WAV.duration(wav) ?? 0, 1.0, accuracy: 0.0001)
        XCTAssertNil(WAV.duration(Data("nope".utf8)))
    }

    func testEarconsAreShortDistinctWavs() {
        let kinds = ["listening", "heard", "needs_you", "done", "stopped", "error"]
        let wavs = kinds.map { ToneSynth.wav(ToneSynth.tones(for: $0)) }
        XCTAssertEqual(Set(wavs).count, kinds.count)
        for w in wavs { XCTAssertLessThan(WAV.duration(w) ?? 9, 0.5) }
    }

    @MainActor
    func testHotkeyParsing() {
        XCTAssertNotNil(PushToTalk.parse("option+space"))
        XCTAssertNotNil(PushToTalk.parse("cmd+shift+k"))
        XCTAssertNil(PushToTalk.parse("option"))
        XCTAssertNil(PushToTalk.parse("hyper+space"))
    }

    // MARK: hands-free segmentation (ADR-0010)

    private func samples(_ amplitude: Double, ms: Int) -> [Int16] {
        (0..<(16 * ms)).map { i in Int16(amplitude * 32767 * sin(Double(i) * 0.3)) }
    }

    func testSegmenterStartsWithPrerollAndEnds() {
        var seg = SpeechSegmenter(maxUtteranceMs: 8000)
        var out = seg.feed(samples(0.001, ms: 1000))  // quiet: fills the preroll only
        XCTAssertTrue(out.isEmpty)
        out = seg.feed(samples(0.3, ms: 500))
        guard case .start(let preroll) = out.first else { return XCTFail("no start: \(out)") }
        XCTAssertEqual(preroll.count, 3)  // 300 ms before the VAD was sure
        XCTAssertTrue(seg.inSpeech)
        out += seg.feed(samples(0.001, ms: 600))
        XCTAssertEqual(out.last, .end(forced: false))
        XCTAssertFalse(seg.inSpeech)
        // Speech audio = preroll + every frame: nothing between start and end is lost.
        let frameBytes = out.reduce(0) { n, o in if case .frame(let d) = o { return n + d.count } else { return n } }
        XCTAssertGreaterThanOrEqual(frameBytes, 500 * 32)
    }

    func testSegmenterCutsAtMaxLength() {
        var seg = SpeechSegmenter(maxUtteranceMs: 1000)
        _ = seg.feed(samples(0.001, ms: 500))
        let out = seg.feed(samples(0.3, ms: 2500))
        XCTAssertEqual(out.filter { $0 == .end(forced: true) }.count, 2)  // two 1 s segments, then a third starts
    }

    func testHandsFreeListenerHoldsOnlyDuringRuns() {
        let l = HandsFreeListener()
        final class Box: @unchecked Sendable {
            var holds: [String] = []
            var emits: [String] = []
        }
        let box = Box()
        l.onSpeechStart = { id in
            box.holds.append(id)
            return true
        }
        l.emit = { e in
            switch e {
            case .start(_, let held, _): box.emits.append("start:\(held)")
            case .frame: break
            case .end(_, let forced): box.emits.append("end:\(forced)")
            }
        }
        l.feed(samples(0.3, ms: 300))  // off: ignored
        XCTAssertTrue(box.emits.isEmpty)
        l.configure(mode: .answer, holdOnSpeech: true, maxUtteranceMs: nil)  // answers never hold
        l.feed(samples(0.001, ms: 500))
        l.feed(samples(0.3, ms: 300))
        l.feed(samples(0.001, ms: 500))
        XCTAssertEqual(box.emits, ["start:false", "end:false"])
        XCTAssertTrue(box.holds.isEmpty)
        l.configure(mode: .run, holdOnSpeech: true, maxUtteranceMs: nil)
        l.feed(samples(0.3, ms: 300))
        XCTAssertEqual(box.holds.count, 1)
        XCTAssertEqual(box.emits.last, "start:true")
        l.mute(true)  // VoxOS speaks: the segment ends, nothing is heard
        XCTAssertEqual(box.emits.last, "end:true")
        l.feed(samples(0.3, ms: 300))
        XCTAssertEqual(box.holds.count, 1)
    }
}
