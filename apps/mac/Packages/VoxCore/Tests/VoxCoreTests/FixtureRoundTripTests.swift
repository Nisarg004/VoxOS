import Foundation
import XCTest

@testable import VoxCore

/// Gate: schemas round-trip (Swift side). Every shared fixture decodes into the generated types and
/// re-encodes to semantically identical JSON.
final class FixtureRoundTripTests: XCTestCase {
    private let fixturesDir = TestPaths.repo.appendingPathComponent("shared/fixtures")

    private func ipcFixtures() throws -> [URL] {
        try FileManager.default
            .contentsOfDirectory(at: fixturesDir.appendingPathComponent("ipc"), includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "json" }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    private func reencode<T: Codable>(_ type: T.Type, _ data: Data) throws -> Data {
        let value = try IPCCoding.makeDecoder().decode(T.self, from: data)
        return try IPCCoding.makeEncoder().encode(value)
    }

    func testIPCFixturesRoundTrip() throws {
        let files = try ipcFixtures()
        XCTAssertFalse(files.isEmpty)
        for file in files {
            let original = try Data(contentsOf: file)
            let envelope = try IPCCoding.makeDecoder().decode(Envelope.self, from: original)
            let messageType = try XCTUnwrap(
                MessageType(rawValue: envelope.type), "unknown type in \(file.lastPathComponent)")

            // Typed payload round trip.
            let payloadData = try IPCCoding.makeEncoder().encode(envelope.payload)
            let typedPayload = try reencode(messageType.payloadType, payloadData)
            assertJSONEqual(typedPayload, payloadData, "payload \(file.lastPathComponent)")
            XCTAssertNoThrow(try envelope.validate(), file.lastPathComponent)

            // Envelope round trip.
            let reencoded = try IPCCoding.makeEncoder().encode(envelope)
            assertJSONEqual(reencoded, original, "envelope \(file.lastPathComponent)")
            XCTAssertFalse(String(decoding: reencoded, as: UTF8.self).contains("null"), "no nulls on the wire")
        }
    }

    func testEveryMessageTypeHasAFixture() throws {
        var covered = Set<String>()
        for file in try ipcFixtures() {
            let envelope = try IPCCoding.makeDecoder().decode(Envelope.self, from: Data(contentsOf: file))
            covered.insert(envelope.type)
        }
        for messageType in MessageType.allCases {
            XCTAssertTrue(covered.contains(messageType.rawValue), "no fixture for \(messageType.rawValue)")
        }
    }

    func testCoreFixturesRoundTrip() throws {
        let cases: [(String, any Codable.Type)] = [
            ("step.json", Step.self), ("task_state.json", TaskState.self), ("skill.json", Skill.self),
        ]
        for (name, type) in cases {
            let original = try Data(contentsOf: fixturesDir.appendingPathComponent("core/\(name)"))
            let reencoded = try reencode(type, original)
            assertJSONEqual(reencoded, original, name)
        }
    }
}
