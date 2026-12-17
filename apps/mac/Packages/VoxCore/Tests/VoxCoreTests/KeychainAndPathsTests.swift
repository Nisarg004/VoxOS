import Foundation
import XCTest

@testable import VoxCore

final class KeychainTests: XCTestCase {
    func testKeyHandoverPassesStoredKeysOnly() throws {
        let keychain = Keychain(service: "com.voxos.tests.\(UUID().uuidString)")
        defer { try? keychain.delete("openrouter_api_key") }
        XCTAssertEqual(KeyHandover.environment(keychain: keychain), ["VOXOS_KEYS_FROM_APP": "1"])
        try keychain.set("k-1", for: "openrouter_api_key")
        XCTAssertEqual(
            KeyHandover.environment(keychain: keychain),
            ["VOXOS_KEYS_FROM_APP": "1", "VOXOS_KEYCHAIN_OPENROUTER_API_KEY": "k-1"])
    }

    func testSetGetDelete() throws {
        let keychain = Keychain(service: "com.voxos.tests.\(UUID().uuidString)")
        let account = "anthropic_api_key"
        defer { try? keychain.delete(account) }

        XCTAssertNil(try keychain.get(account))
        try keychain.set("sk-test-1", for: account)
        XCTAssertEqual(try keychain.get(account), "sk-test-1")
        try keychain.set("sk-test-2", for: account)  // update path
        XCTAssertEqual(try keychain.get(account), "sk-test-2")
        try keychain.delete(account)
        XCTAssertNil(try keychain.get(account))
        XCTAssertNoThrow(try keychain.delete(account))  // deleting a missing item is fine
    }

    func testDefaultService() {
        XCTAssertEqual(Keychain().service, "com.voxos.app")
    }
}

final class SupportPathsTests: XCTestCase {
    func testVoxosHomeOverride() throws {
        let dir = try TestPaths.makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let home = dir.appendingPathComponent("home")
        let paths = try SupportPaths(environment: ["VOXOS_HOME": home.path]).ensureDirectories()
        XCTAssertEqual(paths.home.standardizedFileURL.path, home.standardizedFileURL.path)
        XCTAssertEqual(paths.logs.lastPathComponent, "logs")
        XCTAssertEqual(paths.ipcFile.lastPathComponent, "ipc.json")
        for url in [paths.home, paths.logs] {
            let mode = try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int
            XCTAssertEqual(mode, 0o700)
        }
    }

    func testDefaults() {
        let paths = SupportPaths(environment: [:])
        XCTAssertTrue(paths.home.path.hasSuffix("Library/Application Support/VoxOS"))
        XCTAssertTrue(paths.logs.path.hasSuffix("Library/Logs/VoxOS"))
    }
}
