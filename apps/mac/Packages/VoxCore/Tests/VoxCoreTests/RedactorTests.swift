import XCTest

@testable import VoxCore

final class RedactorTests: XCTestCase {
    private let redactor = BasicRedactor()

    func testEmail() {
        XCTAssertEqual(redactor.redact("mail ravi.k+gst@firm.co.in now"), "mail [EMAIL] now")
    }

    func testIndianPhoneNumbers() {
        XCTAssertEqual(redactor.redact("call 9876543210"), "call [PHONE]")
        XCTAssertEqual(redactor.redact("call +91 98765 43210."), "call [PHONE].")
        XCTAssertEqual(redactor.redact("call +919876543210"), "call [PHONE]")
        XCTAssertEqual(redactor.redact("call 09876543210"), "call [PHONE]")
        // Not a mobile number: starts with 5.
        XCTAssertEqual(redactor.redact("id 5876543210"), "id 5876543210")
    }

    func testPAN() {
        XCTAssertEqual(redactor.redact("PAN ABCPE1234F ok"), "PAN [PAN] ok")
        XCTAssertEqual(redactor.redact("XABCPE1234F"), "XABCPE1234F")
    }

    func testGSTINIsPartiallyMasked() {
        XCTAssertEqual(redactor.redact("GSTIN 27AAPFU0939F1ZV filed"), "GSTIN 27**********1ZV filed")
    }

    func testAadhaar() {
        XCTAssertEqual(redactor.redact("aadhaar 2345 6789 0123"), "aadhaar [AADHAAR]")
        XCTAssertEqual(redactor.redact("aadhaar 234567890123"), "aadhaar [AADHAAR]")
    }

    func testCardNumbersNeedLuhn() {
        XCTAssertEqual(redactor.redact("card 4111 1111 1111 1111"), "card [CARD]")
        XCTAssertEqual(redactor.redact("card 4111-1111-1111-1111"), "card [CARD]")
        XCTAssertEqual(redactor.redact("card 378282246310005"), "card [CARD]")
        // Fails Luhn: not a card, but a 16-digit number is still masked as an account number.
        XCTAssertEqual(redactor.redact("ref 6522123456789012"), "ref [ACCOUNT]")
        // Epoch-ms timestamps stay intact, even Luhn-valid ones (seen in real brain logs).
        XCTAssertTrue(BasicRedactor.luhnValid("1796281295388"))
        XCTAssertEqual(redactor.redact("ts 1796281295388"), "ts 1796281295388")
        XCTAssertEqual(redactor.redact("ts 1764745200123"), "ts 1764745200123")
    }

    func testLeavesOrdinaryTextAlone() {
        let text = "brain ready on port 51234 pid 4242 at 12.5s"
        XCTAssertEqual(redactor.redact(text), text)
    }

    /// Phase 7 gate: the shared fixtures (also run by the brain's test_redaction.py) pass 100 %.
    func testSharedRedactionFixtures() throws {
        struct Case: Decodable { let id, text, expected: String }
        struct File: Decodable { let cases: [Case] }
        let url = TestPaths.repo.appendingPathComponent("shared/fixtures/redaction/cases.json")
        let file = try JSONDecoder().decode(File.self, from: Data(contentsOf: url))
        XCTAssertGreaterThanOrEqual(file.cases.count, 40)
        for c in file.cases {
            XCTAssertEqual(redactor.redact(c.text), c.expected, c.id)
        }
    }

    func testLogLinesAreRedactedJSON() throws {
        let log = Log(category: "t", fileURL: nil)
        let line = log.formatLine(level: .info, event: "user a@b.com", fields: ["pan": "ABCPE1234F", "n": "3"])
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any])
        XCTAssertEqual(object["event"] as? String, "user [EMAIL]")
        XCTAssertEqual(object["pan"] as? String, "[PAN]")
        XCTAssertEqual(object["n"] as? String, "3")
        XCTAssertEqual(object["level"] as? String, "info")
        XCTAssertNotNil(object["ts"] as? NSNumber)
    }

    func testCustomRedactorIsUsed() {
        struct Upper: Redactor { func redact(_ text: String) -> String { text.uppercased() } }
        let line = Log(category: "t", redactor: Upper()).formatLine(level: .info, event: "hi", fields: [:])
        XCTAssertTrue(line.contains("\"HI\""))
    }

    func testLogFileIsWritten() throws {
        let dir = try TestPaths.makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let file = dir.appendingPathComponent("x.jsonl")
        let log = Log(category: "t", fileURL: file)
        log.info("first", ["email": "x@y.io"])
        log.child("c").warning("second")
        let lines = try String(contentsOf: file, encoding: .utf8).split(separator: "\n")
        XCTAssertEqual(lines.count, 2)
        XCTAssertTrue(lines[0].contains("[EMAIL]"))
        XCTAssertTrue(lines[1].contains("\"category\":\"c\""))
    }

    /// Retention / "Delete all local data" rewrite the log in place from the brain (ADR-0018): the next app
    /// line must land at the new end, with no hole of NUL bytes before it.
    func testLogSinkAppendsAfterExternalTruncation() throws {
        let dir = try TestPaths.makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let file = dir.appendingPathComponent("y.jsonl")
        let log = Log(category: "t", fileURL: file)
        log.info("first line that is fairly long so a hole would show")
        let handle = try FileHandle(forWritingTo: file)
        try handle.truncate(atOffset: 0)
        try handle.close()
        log.info("second")
        let data = try Data(contentsOf: file)
        XCTAssertFalse(data.contains(0), "no NUL hole")
        let text = String(decoding: data, as: UTF8.self)
        XCTAssertTrue(text.hasPrefix("{"), text)
        XCTAssertTrue(text.contains("second") && !text.contains("first line"))
        let mode = try FileManager.default.attributesOfItem(atPath: file.path)[.posixPermissions] as? Int
        XCTAssertEqual(mode, 0o600)
    }
}
