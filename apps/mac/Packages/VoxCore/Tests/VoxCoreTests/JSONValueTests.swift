import Foundation
import XCTest

@testable import VoxCore

final class JSONValueTests: XCTestCase {
    private func roundTrip(_ json: String) throws -> String {
        let value = try JSONDecoder().decode(JSONValue.self, from: Data(json.utf8))
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return String(decoding: try encoder.encode(value), as: UTF8.self)
    }

    func testDecodesAllKinds() throws {
        let json = #"{"a":null,"b":true,"c":1.5,"d":"x","e":[1,false],"f":{"g":-3}}"#
        let value = try JSONDecoder().decode(JSONValue.self, from: Data(json.utf8))
        XCTAssertEqual(
            value,
            .object([
                "a": .null, "b": .bool(true), "c": .number(1.5), "d": .string("x"),
                "e": .array([.number(1), .bool(false)]), "f": .object(["g": .number(-3)]),
            ])
        )
        XCTAssertEqual(try roundTrip(json), json)
    }

    func testLargeIntegersRoundTripExactly() throws {
        XCTAssertEqual(try roundTrip("1764745200123"), "1764745200123")
        XCTAssertEqual(
            try roundTrip("[9007199254740992,-9007199254740992,0]"), "[9007199254740992,-9007199254740992,0]")
        let value = try JSONDecoder().decode(JSONValue.self, from: Data("1764745200123".utf8))
        XCTAssertEqual(value.intValue, 1_764_745_200_123)
    }

    func testWholeDoublesEncodeAsIntegers() throws {
        let encoded = try JSONEncoder().encode(JSONValue.number(100.0))
        XCTAssertEqual(String(decoding: encoded, as: UTF8.self), "100")
        XCTAssertEqual(try roundTrip("220.5"), "220.5")
        XCTAssertEqual(try roundTrip("1e3"), "1000")
    }

    func testBoolsAreNotNumbers() throws {
        XCTAssertEqual(try JSONDecoder().decode(JSONValue.self, from: Data("true".utf8)), .bool(true))
        XCTAssertEqual(try JSONDecoder().decode(JSONValue.self, from: Data("1".utf8)), .number(1))
        XCTAssertEqual(try roundTrip("[true,1,0,false]"), "[true,1,0,false]")
    }

    func testHashableAndLiterals() {
        let value: JSONValue = ["seq": 7, "ok": true, "name": "x", "none": nil, "list": [1.5]]
        let set: Set<JSONValue> = [value, value]
        XCTAssertEqual(set.count, 1)
        XCTAssertEqual(value["seq"]?.intValue, 7)
        XCTAssertEqual(value["name"]?.stringValue, "x")
    }
}
