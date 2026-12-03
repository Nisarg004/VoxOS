import XCTest

@testable import VoxGuard

final class PermissionsTests: XCTestCase {
    func testDeepLinks() {
        let expected: [Permission: String] = [
            .microphone: "Privacy_Microphone",
            .accessibility: "Privacy_Accessibility",
            .screenRecording: "Privacy_ScreenCapture",
            .inputMonitoring: "Privacy_ListenEvent",
            .automation: "Privacy_Automation",
        ]
        for permission in Permission.allCases {
            XCTAssertEqual(
                permission.settingsURL.absoluteString,
                "x-apple.systempreferences:com.apple.preference.security?\(expected[permission]!)"
            )
            XCTAssertFalse(permission.why.isEmpty)
        }
    }

    func testReportsCoverEveryPermissionWithoutPrompting() {
        let reports = PermissionsChecker().reports()
        XCTAssertEqual(reports.map(\.permission), Permission.allCases)
        XCTAssertEqual(reports.first { $0.permission == .automation }?.status, .perApp)
        XCTAssertEqual(PermissionStatus.perApp.label, "Checked per app on first use")
    }

    func testOnlyAutomationHasNoRequestAPI() {
        XCTAssertEqual(Permission.allCases.filter { !$0.canRequest }, [.automation])
    }
}
