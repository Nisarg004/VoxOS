import Foundation

/// Routes control-API requests (docs/EVALS.md) to the store. Runs on the main actor, where the state lives.
@MainActor
public struct BenchController {
    public let store: BenchStore

    public init(store: BenchStore) { self.store = store }

    public func handle(_ request: HTTPRequest) -> HTTPResponse {
        let routes: [String: String] = [
            "/__bench/health": "GET", "/__bench/state": "GET", "/__bench/reset": "POST", "/__bench/oracle": "POST",
        ]
        guard let method = routes[request.path] else { return .error(404, "unknown path '\(request.path)'") }
        guard request.method == method else { return .error(405, "\(request.path) takes \(method)") }
        switch request.path {
        case "/__bench/health":
            return HTTPResponse(status: 200, body: store.health)
        case "/__bench/state":
            return HTTPResponse(status: 200, body: store.snapshot)
        default:
            let body: [String: JSONValue]
            do {
                body = try Self.object(request.body)
            } catch {
                return .error(400, error.message)
            }
            do {
                if request.path == "/__bench/reset" {
                    try reset(body)
                } else {
                    try oracle(body)
                }
            } catch {
                return .error(400, error.message)
            }
            return HTTPResponse(status: 200, body: store.snapshot)
        }
    }

    private static func object(_ data: Data) throws(BenchError) -> [String: JSONValue] {
        if data.isEmpty || data.allSatisfy({ $0 == 0x20 || $0 == 0x0A || $0 == 0x0D || $0 == 0x09 }) { return [:] }
        guard let value = try? JSONValue.decode(data) else { throw BenchError("body is not valid JSON") }
        guard let object = value.objectValue else { throw BenchError("body must be a JSON object") }
        return object
    }

    private func reset(_ body: [String: JSONValue]) throws(BenchError) {
        var variant: BenchVariant?
        if let raw = body["variant"], raw != .null {
            guard let name = raw.stringValue, let parsed = BenchVariant(rawValue: name.uppercased()) else {
                throw BenchError("variant must be \"A\", \"B\" or \"C\"")
            }
            variant = parsed
        }
        var seed: Int?
        if let raw = body["seed"], raw != .null {
            guard let parsed = raw.intValue else { throw BenchError("seed must be an integer") }
            seed = parsed
        }
        var scenario: String?
        if let raw = body["scenario"], raw != .null {
            guard let parsed = raw.stringValue else { throw BenchError("scenario must be a string") }
            scenario = parsed
        }
        var screen: BenchScreen?
        if let raw = body["screen"], raw != .null {
            guard let name = raw.stringValue, let parsed = BenchScreen(rawValue: name) else {
                throw BenchError(
                    "unknown screen \(raw.encodedString); screens: \(BenchScreen.allCases.map(\.rawValue))")
            }
            screen = parsed
        }
        var axIDs = AXIDMode.stable
        if let raw = body["ax_ids"], raw != .null {
            guard let name = raw.stringValue, let parsed = AXIDMode(rawValue: name) else {
                throw BenchError("ax_ids must be \"stable\" or \"renamed\"")
            }
            axIDs = parsed
        }
        store.reset(variant: variant, seed: seed, scenario: scenario, screen: screen, axIDs: axIDs)
    }

    private func oracle(_ body: [String: JSONValue]) throws(BenchError) {
        guard let action = body["action"]?.stringValue else {
            throw BenchError("'action' must be \"press\", \"set\" or \"navigate\"")
        }
        switch action {
        case "press":
            guard let id = body["id"]?.stringValue else { throw BenchError("press needs a string 'id'") }
            try store.press(id, via: .oracle)
        case "set":
            guard let id = body["id"]?.stringValue else { throw BenchError("set needs a string 'id'") }
            guard let value = body["value"] else { throw BenchError("set needs a 'value'") }
            try store.set(id, value: value, via: .oracle)
        case "navigate":
            guard let screen = body["screen"]?.stringValue else { throw BenchError("navigate needs a string 'screen'") }
            try store.navigate(screenID: screen, via: .oracle)
        default:
            throw BenchError("unknown action '\(action)'; use press, set or navigate")
        }
    }
}

extension JSONValue {
    var encodedString: String { String(decoding: encoded(), as: UTF8.self) }
}
