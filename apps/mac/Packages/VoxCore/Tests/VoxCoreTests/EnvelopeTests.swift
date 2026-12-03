import Foundation
import XCTest

@testable import VoxCore

final class EnvelopeTests: XCTestCase {
    func testMakeAndDecodePayload() throws {
        let before = epochMilliseconds()
        let envelope = try Envelope.make(.healthPing, payload: HealthPing(seq: 3), replyTo: "r1", taskID: "t1")
        XCTAssertEqual(envelope.type, "health.ping")
        XCTAssertEqual(envelope.messageType, .healthPing)
        XCTAssertNotNil(UUID(uuidString: envelope.id))
        XCTAssertEqual(envelope.id, envelope.id.lowercased())
        XCTAssertGreaterThanOrEqual(envelope.ts, before)
        XCTAssertLessThan(envelope.ts - before, 5_000)
        XCTAssertEqual(envelope.replyTo, "r1")
        XCTAssertEqual(envelope.taskID, "t1")
        XCTAssertNil(envelope.stepID)
        XCTAssertEqual(try envelope.decodePayload(as: HealthPing.self), HealthPing(seq: 3))
    }

    func testEncoderOmitsNils() throws {
        let pong = HealthPong(mode: nil, seq: 1, uptimeS: 2.5, version: "0.1.0")
        let envelope = try Envelope.make(.healthPong, payload: pong, id: "x", ts: 1_764_745_200_123)
        let json = try envelope.jsonString()
        XCTAssertFalse(json.contains("null"))
        XCTAssertFalse(json.contains("reply_to"))
        XCTAssertFalse(json.contains("mode"))
        XCTAssertTrue(json.contains("1764745200123"))
        let back = try IPCCoding.makeDecoder().decode(Envelope.self, from: Data(json.utf8))
        XCTAssertEqual(back, envelope)
    }

    func testValidateRejectsUnknownTypeAndBadPayload() throws {
        let unknown = Envelope(id: "1", payload: [:], replyTo: nil, stepID: nil, taskID: nil, ts: 1, type: "foo.bar")
        XCTAssertThrowsError(try unknown.validate()) { error in
            XCTAssertEqual((error as? IPCValidationError)?.code, .unknownType)
        }
        let bad = Envelope(
            id: "2", payload: ["seq": "seven"], replyTo: nil, stepID: nil, taskID: nil, ts: 1, type: "health.ping")
        XCTAssertThrowsError(try bad.validate()) { error in
            XCTAssertEqual((error as? IPCValidationError)?.code, .badPayload)
        }
    }

    func testLogFieldsNeverIncludePayload() throws {
        let secrets = try Envelope.make(.secretsProvide, payload: SecretsProvide(secrets: ["k": "sk-live-secret"]))
        XCTAssertFalse(secrets.logFields.values.contains { $0.contains("sk-live-secret") })
    }

    func testLatencyStats() throws {
        let stats = try XCTUnwrap(LatencyStats(samplesMs: (1...100).map(Double.init)))
        XCTAssertEqual(stats.n, 100)
        XCTAssertEqual(stats.p50Ms, 50)
        XCTAssertEqual(stats.p95Ms, 95)
        XCTAssertEqual(stats.maxMs, 100)
        let json = String(decoding: try JSONEncoder().encode(stats), as: UTF8.self)
        XCTAssertTrue(json.contains("\"p95_ms\""))
        XCTAssertNil(LatencyStats(samplesMs: []))
    }

    func testTokenFormat() {
        let token = BrainSupervisor.makeToken()
        XCTAssertEqual(token.count, 64)
        XCTAssertTrue(token.allSatisfy { "0123456789abcdef".contains($0) })
        XCTAssertNotEqual(token, BrainSupervisor.makeToken())
    }
}
