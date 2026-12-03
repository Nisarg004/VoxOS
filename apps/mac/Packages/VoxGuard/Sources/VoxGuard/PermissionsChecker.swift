import AVFoundation
import AppKit
import ApplicationServices
import CoreGraphics
import Foundation
import IOKit.hid

/// The macOS privacy permissions VoxOS uses (PRD §4.1).
public enum Permission: String, CaseIterable, Codable, Sendable, Identifiable {
    case microphone
    case accessibility
    case screenRecording = "screen_recording"
    case inputMonitoring = "input_monitoring"
    case automation

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .microphone: "Microphone"
        case .accessibility: "Accessibility"
        case .screenRecording: "Screen Recording"
        case .inputMonitoring: "Input Monitoring"
        case .automation: "Automation"
        }
    }

    /// One sentence on why VoxOS needs it.
    public var why: String {
        switch self {
        case .microphone:
            "VoxOS listens to your voice commands while you hold push-to-talk."
        case .accessibility:
            "VoxOS reads and presses buttons, fields and menus in your apps through the Accessibility API."
        case .screenRecording:
            "VoxOS reads the screen with OCR only when an app exposes no accessibility data."
        case .inputMonitoring:
            "Optional: lets VoxOS pause instantly when you touch the mouse or keyboard during a run."
        case .automation:
            "VoxOS asks each scriptable app (like Finder or Mail) for permission the first time it controls it."
        }
    }

    /// Optional permissions don't block core features.
    public var isOptional: Bool { self == .inputMonitoring || self == .screenRecording }

    /// System Settings deep link to the matching Privacy & Security pane.
    public var settingsURL: URL {
        let anchor: String
        switch self {
        case .microphone: anchor = "Privacy_Microphone"
        case .accessibility: anchor = "Privacy_Accessibility"
        case .screenRecording: anchor = "Privacy_ScreenCapture"
        case .inputMonitoring: anchor = "Privacy_ListenEvent"
        case .automation: anchor = "Privacy_Automation"
        }
        return URL(string: "x-apple.systempreferences:com.apple.preference.security?\(anchor)")!
    }

    /// Whether there is an API to show the system prompt (Automation is prompted per app on first use).
    public var canRequest: Bool { self != .automation }
}

public enum PermissionStatus: String, Codable, Sendable {
    case granted
    case denied
    case notDetermined = "not_determined"
    /// Automation: decided per target app, the first time VoxOS controls it.
    case perApp = "per_app"

    /// Text label (status is never shown by colour alone).
    public var label: String {
        switch self {
        case .granted: "Granted"
        case .denied: "Not granted"
        case .notDetermined: "Not requested yet"
        case .perApp: "Checked per app on first use"
        }
    }
}

public struct PermissionReport: Codable, Sendable, Equatable, Identifiable {
    public let permission: Permission
    public let status: PermissionStatus
    public var id: String { permission.rawValue }
}

/// Reads permission status without triggering any system prompt; `request` shows the prompt.
public struct PermissionsChecker: Sendable {
    public init() {}

    public func status(of permission: Permission) -> PermissionStatus {
        switch permission {
        case .microphone:
            switch AVCaptureDevice.authorizationStatus(for: .audio) {
            case .authorized: return .granted
            case .notDetermined: return .notDetermined
            case .denied, .restricted: return .denied
            @unknown default: return .denied
            }
        case .accessibility:
            return AXIsProcessTrusted() ? .granted : .denied
        case .screenRecording:
            return CGPreflightScreenCaptureAccess() ? .granted : .denied
        case .inputMonitoring:
            switch IOHIDCheckAccess(kIOHIDRequestTypeListenEvent) {
            case kIOHIDAccessTypeGranted: return .granted
            case kIOHIDAccessTypeDenied: return .denied
            default: return .notDetermined
            }
        case .automation:
            return .perApp
        }
    }

    public func reports() -> [PermissionReport] {
        Permission.allCases.map { PermissionReport(permission: $0, status: status(of: $0)) }
    }

    /// Shows the system prompt where an API exists. macOS only prompts once; after that the user
    /// must use System Settings (see `openSettings`).
    @discardableResult
    public func request(_ permission: Permission) async -> PermissionStatus {
        switch permission {
        case .microphone:
            _ = await AVCaptureDevice.requestAccess(for: .audio)
        case .accessibility:
            // "AXTrustedCheckOptionPrompt" == kAXTrustedCheckOptionPrompt (a C global, not concurrency-safe).
            let options = ["AXTrustedCheckOptionPrompt": true] as CFDictionary
            _ = AXIsProcessTrustedWithOptions(options)
        case .screenRecording:
            _ = CGRequestScreenCaptureAccess()
        case .inputMonitoring:
            _ = IOHIDRequestAccess(kIOHIDRequestTypeListenEvent)
        case .automation:
            break
        }
        return status(of: permission)
    }

    @MainActor
    public func openSettings(for permission: Permission) {
        NSWorkspace.shared.open(permission.settingsURL)
    }
}
