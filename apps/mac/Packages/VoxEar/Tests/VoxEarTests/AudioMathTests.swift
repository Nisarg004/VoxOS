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
}
