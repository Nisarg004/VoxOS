import Foundation
import XCTest

@testable import VoxCore

enum TestPaths {
    /// <repo>/ from apps/mac/Packages/VoxCore/Tests/VoxCoreTests/TestSupport.swift
    static let repo: URL = {
        var url = URL(fileURLWithPath: #filePath)
        for _ in 0..<7 { url.deleteLastPathComponent() }
        return url
    }()

    static func makeTempDir() throws -> URL {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("voxos-tests-\(UUID().uuidString.prefix(8))", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }
}

/// Semantic JSON equality (NSDictionary/NSArray/NSNumber comparison).
func assertJSONEqual(
    _ lhs: Data, _ rhs: Data, _ message: String = "", file: StaticString = #filePath, line: UInt = #line
) {
    do {
        let a = try JSONSerialization.jsonObject(with: lhs, options: [.fragmentsAllowed])
        let b = try JSONSerialization.jsonObject(with: rhs, options: [.fragmentsAllowed])
        let equal = (a as AnyObject).isEqual(b)
        XCTAssertTrue(
            equal,
            "\(message)\nexpected: \(String(decoding: rhs, as: UTF8.self))\nactual:   \(String(decoding: lhs, as: UTF8.self))",
            file: file,
            line: line
        )
    } catch {
        XCTFail("invalid JSON: \(error) \(message)", file: file, line: line)
    }
}

let testLog = Log(category: "tests", fileURL: nil, minimumLevel: .warning)
