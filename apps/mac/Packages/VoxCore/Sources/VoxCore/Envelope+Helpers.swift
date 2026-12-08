import Foundation

/// JSON coders for IPC traffic. Synthesized `Codable` already omits `nil` optionals
/// (`encodeIfPresent`), so no `null`s go on the wire for absent fields.
public enum IPCCoding {
    public static func makeEncoder() -> JSONEncoder {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        return encoder
    }

    public static func makeDecoder() -> JSONDecoder {
        JSONDecoder()
    }

    /// Converts any Encodable value into a JSON object (for `Envelope.payload`).
    public static func jsonObject(from value: some Encodable) throws -> [String: JSONValue] {
        let data = try makeEncoder().encode(value)
        return try makeDecoder().decode([String: JSONValue].self, from: data)
    }
}

/// Milliseconds since the Unix epoch.
public func epochMilliseconds(_ date: Date = Date()) -> Int {
    Int((date.timeIntervalSince1970 * 1000).rounded())
}

extension Envelope {
    /// Builds an envelope with a fresh lowercase UUID and `ts` = now (epoch ms).
    public static func make(
        _ type: MessageType,
        payload: some Encodable,
        replyTo: String? = nil,
        taskID: String? = nil,
        stepID: String? = nil,
        id: String = UUID().uuidString.lowercased(),
        ts: Int = epochMilliseconds()
    ) throws -> Envelope {
        Envelope(
            id: id,
            payload: try IPCCoding.jsonObject(from: payload),
            replyTo: replyTo,
            stepID: stepID,
            taskID: taskID,
            ts: ts,
            type: type.rawValue
        )
    }

    /// The registered message type, or `nil` for an unknown `type` string.
    public var messageType: MessageType? { MessageType(rawValue: type) }

    /// Decodes `payload` as a typed value.
    public func decodePayload<P: Decodable>(as _: P.Type = P.self) throws -> P {
        let data = try IPCCoding.makeEncoder().encode(payload)
        return try IPCCoding.makeDecoder().decode(P.self, from: data)
    }

    /// Validates `payload` against the type registered for `type`.
    /// Throws `IPCValidationError` with the protocol error code on failure.
    public func validate() throws {
        guard let messageType else {
            throw IPCValidationError(code: .unknownType, message: "no schema for type \(type)")
        }
        do {
            _ = try decodePayload(as: messageType.payloadType)
        } catch {
            // Never echo payload contents: they may be secrets.
            throw IPCValidationError(code: .badPayload, message: "payload does not match \(type)")
        }
    }

    /// Encodes the envelope to a JSON string for a WebSocket text frame.
    public func jsonString() throws -> String {
        let data = try IPCCoding.makeEncoder().encode(self)
        return String(decoding: data, as: UTF8.self)
    }

    /// Log-safe description: never includes the payload.
    public var logFields: [String: String] {
        var fields = ["id": id, "type": type]
        if let replyTo { fields["reply_to"] = replyTo }
        if let taskID { fields["task_id"] = taskID }
        if let stepID { fields["step_id"] = stepID }
        return fields
    }
}

/// Error codes from docs/IPC.md.
public enum IPCErrorCode: String, Sendable {
    case badJSON = "bad_json"
    case badEnvelope = "bad_envelope"
    case unknownType = "unknown_type"
    case badPayload = "bad_payload"
}

public struct IPCValidationError: Error, Equatable, Sendable {
    public let code: IPCErrorCode
    public let message: String
}

extension ActionTarget {
    /// An element target (AX / DOM), no point (the vision tier's `point` is ADR-0015).
    public init(candidateID: String?, fingerprint: Fingerprint?) {
        self.init(candidateID: candidateID, fingerprint: fingerprint, point: nil)
    }
}
