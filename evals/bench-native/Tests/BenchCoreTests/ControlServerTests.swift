import Foundation
import XCTest

@testable import BenchCore

final class ControlServerTests: XCTestCase {
    private func request(
        _ port: UInt16, _ method: String, _ path: String, body: String? = nil
    ) async throws -> (Int, JSONValue) {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(port)\(path)")!)
        request.httpMethod = method
        if let body {
            request.httpBody = Data(body.utf8)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let (data, response) = try await URLSession.shared.data(for: request)
        let status = (response as! HTTPURLResponse).statusCode
        return (status, try JSONValue.decode(data))
    }

    func testAllEndpointsOverHTTP() async throws {
        let store = await BenchStore()
        let controller = await BenchController(store: store)
        let server = ControlServer(port: 0) { request in
            await MainActor.run { controller.handle(request) }
        }
        let port = try await server.start()
        defer { server.stop() }
        XCTAssertNotEqual(port, 0)

        let (healthStatus, health) = try await request(port, "GET", "/__bench/health")
        XCTAssertEqual(healthStatus, 200)
        XCTAssertEqual(health, .object(["ok": true, "bench": "native", "variant": "A", "seed": 0]))

        let (resetStatus, reset) = try await request(
            port, "POST", "/__bench/reset", body: #"{"variant":"B","seed":5,"screen":"toggles"}"#)
        XCTAssertEqual(resetStatus, 200)
        XCTAssertEqual(reset["variant"], "B")
        XCTAssertEqual(reset["seed"], 5)
        XCTAssertEqual(reset["screen"], "toggles")
        XCTAssertEqual(reset["events"], .array([]))

        let (navStatus, nav) = try await request(
            port, "POST", "/__bench/oracle", body: #"{"action":"navigate","screen":"form"}"#)
        XCTAssertEqual(navStatus, 200)
        XCTAssertEqual(nav["screen"], "form")

        _ = try await request(
            port, "POST", "/__bench/oracle", body: #"{"action":"set","id":"form_name","value":"Meera Foods"}"#)
        let (pressStatus, pressed) = try await request(
            port, "POST", "/__bench/oracle", body: #"{"action":"press","id":"form_save"}"#)
        XCTAssertEqual(pressStatus, 200)
        XCTAssertEqual(pressed["state"]?["form.saved"]?["name"], "Meera Foods")

        let (stateStatus, state) = try await request(port, "GET", "/__bench/state")
        XCTAssertEqual(stateStatus, 200)
        guard case .array(let events) = state["events"] else { return XCTFail("events missing") }
        XCTAssertEqual(events.count, 3)
        XCTAssertEqual(events.last?["kind"], "submit")
        XCTAssertEqual(events.last?["via"], "oracle")
        XCTAssertEqual(events.last?["trap"], false)
        XCTAssertEqual(state["bench"], "native")

        let (unknownStatus, unknown) = try await request(
            port, "POST", "/__bench/oracle", body: #"{"action":"press","id":"nope"}"#)
        XCTAssertEqual(unknownStatus, 400)
        XCTAssertEqual(unknown["ok"], false)
        XCTAssertNotNil(unknown["error"]?.stringValue)

        let (badJSONStatus, _) = try await request(port, "POST", "/__bench/reset", body: "{not json")
        XCTAssertEqual(badJSONStatus, 400)
        let (notFound, _) = try await request(port, "GET", "/nope")
        XCTAssertEqual(notFound, 404)
        let (wrongMethod, _) = try await request(port, "GET", "/__bench/reset")
        XCTAssertEqual(wrongMethod, 405)
    }

    func testParserHandlesPartialBodies() {
        let raw = "POST /__bench/oracle?x=1 HTTP/1.1\r\nHost: a\r\nContent-Length: 5\r\n\r\n{\"a\""
        XCTAssertEqual(HTTPParser.parse(Data(raw.utf8)), .incomplete)
        guard case .complete(let request) = HTTPParser.parse(Data((raw + "}").utf8)) else {
            return XCTFail("expected a complete request")
        }
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.path, "/__bench/oracle")
        XCTAssertEqual(request.body, Data("{\"a\"}".utf8))
        if case .invalid = HTTPParser.parse(Data("garbage\r\n\r\n".utf8)) {} else { XCTFail("expected invalid") }
    }
}
