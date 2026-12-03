import Foundation

/// A parsed HTTP/1.1 request (only what the control API needs).
public struct HTTPRequest: Sendable, Equatable {
    public let method: String
    public let path: String
    public let headers: [String: String]
    public let body: Data

    public init(method: String, path: String, headers: [String: String] = [:], body: Data = Data()) {
        self.method = method
        self.path = path
        self.headers = headers
        self.body = body
    }
}

public struct HTTPResponse: Sendable, Equatable {
    public let status: Int
    public let body: JSONValue

    public init(status: Int, body: JSONValue) {
        self.status = status
        self.body = body
    }

    public static func error(_ status: Int, _ message: String) -> HTTPResponse {
        HTTPResponse(status: status, body: .object(["ok": false, "error": .string(message)]))
    }

    static func reason(_ status: Int) -> String {
        switch status {
        case 200: "OK"
        case 400: "Bad Request"
        case 404: "Not Found"
        case 405: "Method Not Allowed"
        case 413: "Payload Too Large"
        default: "Internal Server Error"
        }
    }

    /// Serialized response with `Content-Length` and `Connection: close`.
    public func serialized() -> Data {
        let payload = body.encoded()
        var head = "HTTP/1.1 \(status) \(Self.reason(status))\r\n"
        head += "Content-Type: application/json\r\n"
        head += "Content-Length: \(payload.count)\r\n"
        head += "Connection: close\r\n\r\n"
        return Data(head.utf8) + payload
    }
}

/// Incremental parser: feed bytes until it returns a complete request.
public enum HTTPParser {
    public static let maxSize = 1 << 20

    public enum Outcome: Equatable, Sendable {
        case incomplete
        case complete(HTTPRequest)
        case invalid(String)
    }

    public static func parse(_ buffer: Data) -> Outcome {
        guard let headerEnd = buffer.range(of: Data("\r\n\r\n".utf8)) else {
            return buffer.count > maxSize ? .invalid("headers too large") : .incomplete
        }
        guard let head = String(data: buffer[buffer.startIndex..<headerEnd.lowerBound], encoding: .utf8) else {
            return .invalid("headers are not UTF-8")
        }
        let lines = head.components(separatedBy: "\r\n")
        let requestLine = lines[0].split(separator: " ")
        guard requestLine.count == 3, requestLine[2].hasPrefix("HTTP/1.") else { return .invalid("bad request line") }
        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
            guard let colon = line.firstIndex(of: ":") else { return .invalid("bad header line") }
            let name = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
            headers[name] = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
        }
        let length: Int
        if let raw = headers["content-length"] {
            guard let value = Int(raw), value >= 0 else { return .invalid("bad Content-Length") }
            length = value
        } else {
            length = 0
        }
        guard length <= maxSize else { return .invalid("body too large") }
        let bodyStart = headerEnd.upperBound
        guard buffer.endIndex - bodyStart >= length else { return .incomplete }
        let body = Data(buffer[bodyStart..<(bodyStart + length)])
        var path = String(requestLine[1])
        if let query = path.firstIndex(of: "?") { path = String(path[..<query]) }
        return .complete(HTTPRequest(method: String(requestLine[0]), path: path, headers: headers, body: body))
    }
}
