import Foundation

/// SplitMix64: tiny, fast and identical on every platform, so a seed always yields the same data.
public struct SeededGenerator: RandomNumberGenerator, Sendable {
    private var state: UInt64

    public init(seed: Int) {
        state = UInt64(bitPattern: Int64(seed)) &+ 0x9E37_79B9_7F4A_7C15
    }

    public mutating func next() -> UInt64 {
        state &+= 0x9E37_79B9_7F4A_7C15
        var value = state
        value = (value ^ (value >> 30)) &* 0xBF58_476D_1CE4_E5B9
        value = (value ^ (value >> 27)) &* 0x94D0_49BB_1331_11EB
        return value ^ (value >> 31)
    }

    /// Uniform integer in `0..<bound` (bound > 0). Modulo bias is irrelevant here; determinism is what matters.
    public mutating func below(_ bound: Int) -> Int {
        Int(next() % UInt64(bound))
    }

    /// Deterministic Fisher-Yates shuffle (the standard library's shuffle is not guaranteed stable across versions).
    public mutating func shuffled<T>(_ items: [T]) -> [T] {
        var result = items
        guard result.count > 1 else { return result }
        for index in stride(from: result.count - 1, to: 0, by: -1) {
            result.swapAt(index, below(index + 1))
        }
        return result
    }
}

/// A fictional client shown on the `list` screen.
public struct BenchClient: Equatable, Hashable, Sendable, Identifiable {
    /// 1-based row number in seed order; element id `list_row_<row>`.
    public let row: Int
    /// Fake client id such as `CL-4821`.
    public let clientID: String
    public let name: String
    public let city: String

    public var id: Int { row }
    public var elementID: String { "list_row_\(row)" }
}

/// A fictional filing row shown on the `table` screen.
public struct BenchFiling: Equatable, Hashable, Sendable, Identifiable {
    /// 1-based row number in seed order; element id `table_row_<row>`.
    public let row: Int
    /// Fake reference such as `RT-1007`.
    public let ref: String
    public let client: String
    public let period: String
    /// Sort key for `period` (months since year 0).
    public let periodIndex: Int
    public let amount: Int
    public let status: String

    public var id: Int { row }
    public var elementID: String { "table_row_\(row)" }
}

/// Deterministic, clearly fictional data for a seed.
public enum SeedData {
    static let firstParts = [
        "Asha", "Bharat", "Chandra", "Devika", "Ekta", "Falguni", "Gopal", "Harsha", "Indu", "Jatin", "Kavya",
        "Lalit", "Meera", "Naveen", "Ojas", "Pallavi", "Rohan", "Sarita", "Tanmay", "Uma", "Varun", "Yamini",
    ]
    static let suffixes = [
        "Traders", "Enterprises", "Textiles", "Foods", "Logistics", "Studio", "Agencies", "Works", "Exports",
        "Hardware",
    ]
    static let cities = ["Pune", "Indore", "Surat", "Nagpur", "Mysuru", "Kochi", "Jaipur", "Bhopal"]
    static let months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    public static let statuses = ["Filed", "Pending", "Draft", "Overdue"]

    public static func clients(seed: Int, count: Int = 12) -> [BenchClient] {
        var rng = SeededGenerator(seed: seed)
        let firsts = rng.shuffled(firstParts)
        var usedIDs = Set<Int>()
        return (0..<count).map { index in
            let suffix = suffixes[rng.below(suffixes.count)]
            var number = 1000 + rng.below(9000)
            while usedIDs.contains(number) { number = 1000 + rng.below(9000) }
            usedIDs.insert(number)
            return BenchClient(
                row: index + 1,
                clientID: "CL-\(number)",
                name: "\(firsts[index % firsts.count]) \(suffix)",
                city: cities[rng.below(cities.count)]
            )
        }
    }

    public static func filings(seed: Int, count: Int = 20) -> [BenchFiling] {
        var rng = SeededGenerator(seed: seed &+ 7919)
        let clientNames = clients(seed: seed).map(\.name)
        return (0..<count).map { index in
            let month = rng.below(12)
            let year = 2024 + rng.below(2)
            return BenchFiling(
                row: index + 1,
                ref: "RT-\(1001 + index)",
                client: clientNames[rng.below(clientNames.count)],
                period: "\(months[month]) \(year)",
                periodIndex: year * 12 + month,
                amount: (1 + rng.below(2500)) * 100,
                status: statuses[rng.below(statuses.count)]
            )
        }
    }

    /// Items revealed on the `slow` screen (`count` of them).
    public static func slowItems(seed: Int, count: Int) -> [String] {
        let names = clients(seed: seed).map(\.name)
        return (0..<count).map { "Document \($0 + 1) - \(names[$0 % names.count])" }
    }
}
