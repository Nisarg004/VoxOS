import Foundation

/// Removes PII from text before it is logged (PRD §8). Pluggable so later phases can add rules.
public protocol Redactor: Sendable {
    func redact(_ text: String) -> String
}

/// Passes text through unchanged (tests only).
public struct NoRedactor: Redactor {
    public init() {}
    public func redact(_ text: String) -> String { text }
}

/// Default rules: emails, GSTIN (partial mask), PAN, card numbers (Luhn-valid, 13–19 digits, IIN 2–6/8),
/// Indian mobile numbers, Aadhaar (12 digits). Order matters: longer/more specific patterns first.
public struct BasicRedactor: Redactor {
    private struct Rule: @unchecked Sendable {  // NSRegularExpression is immutable and thread-safe.
        let regex: NSRegularExpression
        let replace: @Sendable (String) -> String?  // nil = keep the match as is
    }

    private let rules: [Rule]

    public init() {
        func rule(_ pattern: String, _ replace: @escaping @Sendable (String) -> String?) -> Rule {
            // Patterns are constants; a failure here is a programming error.
            // swiftlint:disable:next force_try
            Rule(regex: try! NSRegularExpression(pattern: pattern), replace: replace)
        }
        let noAlnumBefore = "(?<![A-Za-z0-9])"
        let noAlnumAfter = "(?![A-Za-z0-9])"
        let noDigitBefore = "(?<![0-9])"
        let noDigitAfter = "(?![0-9])"
        rules = [
            rule("[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}") { _ in "[EMAIL]" },
            rule("\(noAlnumBefore)[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\(noAlnumAfter)") {
                BasicRedactor.maskGSTIN($0)
            },
            rule("\(noAlnumBefore)[A-Z]{5}[0-9]{4}[A-Z]\(noAlnumAfter)") { _ in "[PAN]" },
            // Card IIN ranges start with 2–6 or 8 (RuPay); this also spares epoch-ms timestamps (1…).
            rule("\(noDigitBefore)[2-68](?:[ -]?[0-9]){12,18}\(noDigitAfter)") {
                BasicRedactor.luhnValid($0) ? "[CARD]" : nil
            },
            // Phone before Aadhaar so "+919876543210" is not read as a 12-digit Aadhaar.
            rule("(?:\\+91[ -]?|(?<![0-9])0|(?<![0-9+]))[6-9][0-9]{4}[ -]?[0-9]{5}\(noDigitAfter)") { _ in
                "[PHONE]"
            },
            rule("(?<![0-9+])[2-9][0-9]{3}[ -]?[0-9]{4}[ -]?[0-9]{4}\(noDigitAfter)") { _ in "[AADHAAR]" },
        ]
    }

    public func redact(_ text: String) -> String {
        var result = text
        for rule in rules {
            let ns = result as NSString
            let matches = rule.regex.matches(in: result, range: NSRange(location: 0, length: ns.length))
            guard !matches.isEmpty else { continue }
            let output = NSMutableString(string: result)
            for match in matches.reversed() {
                if let replacement = rule.replace(ns.substring(with: match.range)) {
                    output.replaceCharacters(in: match.range, with: replacement)
                }
            }
            result = output as String
        }
        return result
    }

    /// Keeps the state code (first 2) and the last 3 characters: `27**********1ZV`.
    static func maskGSTIN(_ gstin: String) -> String {
        let chars = Array(gstin)
        guard chars.count == 15 else { return "[GSTIN]" }
        return String(chars[0..<2]) + String(repeating: "*", count: 10) + String(chars[12...])
    }

    static func luhnValid(_ candidate: String) -> Bool {
        let digits = candidate.compactMap { $0.wholeNumberValue }
        guard (13...19).contains(digits.count) else { return false }
        var sum = 0
        for (index, digit) in digits.reversed().enumerated() {
            if index % 2 == 1 {
                let doubled = digit * 2
                sum += doubled > 9 ? doubled - 9 : doubled
            } else {
                sum += digit
            }
        }
        return sum % 10 == 0
    }
}
