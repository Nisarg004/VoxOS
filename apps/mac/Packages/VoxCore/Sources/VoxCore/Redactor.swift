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

/// The shared PII rules (PRD §8, ADR-0018): emails, UPI ids, GSTIN (partial mask), PAN, card numbers (Luhn,
/// 13–19 digits, IIN 2–6/8), Indian mobile numbers, Aadhaar, bank account numbers. The brain runs the same
/// patterns (`trust/redaction.py`); both are held to `shared/fixtures/redaction/cases.json`. Digits are ASCII
/// or Devanagari. Order matters: more specific patterns first.
public struct BasicRedactor: Redactor {
    /// What a rule sees: the matched text and the text just before it (account keywords).
    private struct Rule: @unchecked Sendable {  // NSRegularExpression is immutable and thread-safe.
        let regex: NSRegularExpression
        let replace: @Sendable (_ match: String, _ before: String) -> String?  // nil = keep the match
    }

    /// Words that mark the next number as a bank account even when it is short or timestamp-shaped.
    static let accountKeywords = ["a/c", "acct", "account", "acc no", "khata", "खाता", "bank"]
    static let accountContext = 24

    private let rules: [Rule]

    public init() {
        func rule(_ pattern: String, _ replace: @escaping @Sendable (String, String) -> String?) -> Rule {
            // Patterns are constants; a failure here is a programming error.
            // swiftlint:disable:next force_try
            Rule(regex: try! NSRegularExpression(pattern: pattern), replace: replace)
        }
        let digit = "[0-9\u{0966}-\u{096F}]"
        let notAlnumBefore = "(?<![A-Za-z0-9])"
        let notAlnumAfter = "(?![A-Za-z0-9])"
        let notDigitBefore = "(?<![0-9\u{0966}-\u{096F}])"
        let notDigitAfter = "(?![0-9\u{0966}-\u{096F}])"
        rules = [
            rule("[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}") { _, _ in "[EMAIL]" },
            rule("(?<![A-Za-z0-9._-])[A-Za-z0-9._-]{2,}@[A-Za-z]{2,}(?![A-Za-z0-9.@])") { _, _ in "[UPI]" },
            rule("\(notAlnumBefore)[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\(notAlnumAfter)") { match, _ in
                BasicRedactor.maskGSTIN(match)
            },
            rule("\(notAlnumBefore)[A-Z]{5}[0-9]{4}[A-Z]\(notAlnumAfter)") { _, _ in "[PAN]" },
            // Card IIN ranges start with 2–6 or 8 (RuPay); this also spares epoch timestamps (1…).
            rule("\(notDigitBefore)[2-68\u{0968}-\u{096C}\u{096E}](?:[ -]?\(digit)){12,18}\(notDigitAfter)") {
                match, _ in BasicRedactor.luhnValid(match) ? "[CARD]" : nil
            },
            // Phone before Aadhaar so "+919876543210" is not read as a 12-digit Aadhaar.
            rule(
                "(?:\\+91[ -]?|\(notDigitBefore)[0\u{0966}]|(?<![0-9\u{0966}-\u{096F}+]))"
                    + "[6-9\u{096C}-\u{096F}]\(digit){4}[ -]?\(digit){5}\(notDigitAfter)"
            ) { _, _ in "[PHONE]" },
            rule(
                "(?<![0-9\u{0966}-\u{096F}+])[2-9\u{0968}-\u{096F}]\(digit){3}[ -]?\(digit){4}[ -]?\(digit){4}"
                    + notDigitAfter
            ) { _, _ in "[AADHAAR]" },
            rule("(?<![0-9\u{0966}-\u{096F}A-Za-z])\(digit){9,18}(?![0-9\u{0966}-\u{096F}A-Za-z])") { match, before in
                BasicRedactor.account(match, before: before)
            },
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
                let start = max(0, match.range.location - Self.accountContext)
                let before = ns.substring(with: NSRange(location: start, length: match.range.location - start))
                if let replacement = rule.replace(ns.substring(with: match.range), before) {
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

    /// Unix time in seconds (10 digits) or milliseconds (13 digits), years 2017–2033: log timestamps.
    static func epochShaped(_ digits: [Int]) -> Bool {
        (digits.count == 10 || digits.count == 13) && digits[0] == 1 && digits[1] >= 5
    }

    /// A bank account: any 9–18 digit run after an account keyword; otherwise 11+ digits that are not a
    /// timestamp.
    static func account(_ match: String, before: String) -> String? {
        let lowered = before.lowercased()
        if accountKeywords.contains(where: { lowered.contains($0) }) { return "[ACCOUNT]" }
        let digits = match.compactMap { $0.wholeNumberValue }
        return digits.count >= 11 && !epochShaped(digits) ? "[ACCOUNT]" : nil
    }
}
