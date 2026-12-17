import Foundation

/// Provider keys from the app's Keychain, handed to the brain in its launch environment (ADR-0033). The brain
/// moves them into memory at once (`adopt_handed_keys`). Never arguments, files, logs or IPC.
public enum KeyHandover {
    /// Tells the brain the app looked, so the brain never runs `security` (macOS would prompt for it).
    static let marker = "VOXOS_KEYS_FROM_APP"
    static let prefix = "VOXOS_KEYCHAIN_"
    /// Keychain account → key name. Same table as `ENV_NAMES` in `providers/secrets.py`.
    public static let accounts = [
        "openrouter_api_key": "OPENROUTER_API_KEY",
        "sarvam_api_key": "SARVAM_API_KEY",
    ]

    /// Their own prefix keeps the documented order: process environment, `.env`, then the Keychain.
    public static func environment(keychain: Keychain = Keychain(), log: Log? = nil) -> [String: String] {
        var env = [marker: "1"]
        for (account, name) in accounts {
            do {
                if let value = try keychain.get(account), !value.isEmpty { env[prefix + name] = value }
            } catch {
                log?.warning("keys.unreadable", ["account": account, "error": "\(error)"])
            }
        }
        return env
    }
}
