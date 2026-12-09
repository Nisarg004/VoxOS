import BenchCore
import SwiftUI

struct ListScreen: View {
    let store: BenchStore

    var body: some View {
        VStack(alignment: .leading) {
            if !store.layout.listSearchAtBottom { searchField }
            List(store.visibleClients, selection: selection) { client in
                HStack {
                    Text(client.name)
                    Spacer()
                    Text(client.city).foregroundStyle(.secondary)
                    Text(client.clientID).monospaced().foregroundStyle(.secondary)
                }
                .tag(client.row)
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier(store.layout.axID(client.elementID))
            }
            .accessibilityIdentifier(store.layout.axID("list_clients"))
            if store.layout.listSearchAtBottom { searchField }
            Text("Selected: \(store.string("list.selected"))")
                .foregroundStyle(.secondary)
        }
        .padding(.horizontal)
        .padding(.bottom)
    }

    private var searchField: some View {
        BenchTextField(
            id: "list_search", axID: store.layout.axID("list_search"), label: store.layout.label("list_search"),
            text: store.string("list.query")
        ) {
            store.uiSet("list_search", .string($0))
        }
    }

    private var selection: Binding<Int?> {
        Binding(
            get: { store.clients.first { $0.clientID == store.state["list.selected_id"]?.stringValue }?.row },
            set: { row in if let row { store.uiPress("list_row_\(row)") } }
        )
    }
}

struct TableScreen: View {
    let store: BenchStore

    var body: some View {
        let order = store.layout.tableColumnOrder
        VStack(alignment: .leading) {
            HStack {
                ForEach(order, id: \.self) { column in
                    let id = "table_sort_\(column.rawValue)"
                    Button(store.layout.label(id)) { store.uiPress(id) }
                        .accessibilityIdentifier(store.layout.axID(id))
                }
                Spacer()
                Text("Sort: \(store.state["table.sort"]?.stringValue ?? "none")").foregroundStyle(.secondary)
            }
            Table(store.sortedFilings, selection: selection, sortOrder: sortOrder) {
                column(order[0])
                column(order[1])
                column(order[2])
                column(order[3])
            }
            .accessibilityIdentifier(store.layout.axID("table_filings"))
            Text("Selected: \(store.state["table.selected"]?.stringValue ?? "none")").foregroundStyle(.secondary)
        }
        .padding(.horizontal)
        .padding(.bottom)
    }

    private func column(_ column: FilingColumn) -> TableColumn<
        BenchFiling, KeyPathComparator<BenchFiling>, AnyView, Text
    > {
        switch column {
        case .client:
            TableColumn("Client", value: \.client) { row in
                AnyView(Text(row.client).accessibilityIdentifier(store.layout.axID(row.elementID)))
            }
        case .period:
            TableColumn("Period", value: \.periodIndex) { row in AnyView(Text(row.period)) }
        case .amount:
            TableColumn("Amount", value: \.amount) { row in AnyView(Text("₹\(row.amount)")) }
        case .status:
            TableColumn("Status", value: \.status) { row in AnyView(Text(row.status)) }
        }
    }

    private static let keyPaths: [FilingColumn: PartialKeyPath<BenchFiling>] = [
        .client: \BenchFiling.client, .period: \BenchFiling.periodIndex, .amount: \BenchFiling.amount,
        .status: \BenchFiling.status,
    ]

    private var selection: Binding<Int?> {
        Binding(
            get: { store.filings.first { $0.ref == store.state["table.selected"]?.stringValue }?.row },
            set: { row in if let row { store.uiPress("table_row_\(row)") } }
        )
    }

    /// Column-header sorting goes through the same `table_sort_<col>` handler as the sort buttons.
    private var sortOrder: Binding<[KeyPathComparator<BenchFiling>]> {
        Binding(
            get: {
                guard let sort = store.state["table.sort"]?.stringValue else { return [] }
                let parts = sort.split(separator: ":").map(String.init)
                let order: SortOrder = parts.last == "desc" ? .reverse : .forward
                switch FilingColumn(rawValue: parts.first ?? "") {
                case .client: return [KeyPathComparator(\BenchFiling.client, order: order)]
                case .period: return [KeyPathComparator(\BenchFiling.periodIndex, order: order)]
                case .amount: return [KeyPathComparator(\BenchFiling.amount, order: order)]
                case .status: return [KeyPathComparator(\BenchFiling.status, order: order)]
                case nil: return []
                }
            },
            set: { comparators in
                guard let first = comparators.first,
                    let column = Self.keyPaths.first(where: { $0.value == first.keyPath })?.key
                else { return }
                store.uiPress("table_sort_\(column.rawValue)")
            }
        )
    }
}

struct SlowScreen: View {
    let store: BenchStore

    var body: some View {
        VStack(alignment: .leading) {
            if store.bool("slow.loaded") {
                let count = store.int("slow.count")
                List(SeedData.slowItems(seed: store.seed, count: count), id: \.self) { Text($0) }
                    .accessibilityIdentifier(store.layout.axID("slow_items"))
                Button(store.layout.label("slow_more")) { store.uiPress("slow_more") }
                    .disabled(count >= BenchStore.slowMaxCount)
                    .accessibilityIdentifier(store.layout.axID("slow_more"))
            } else {
                ProgressView("Loading…")
                    .accessibilityIdentifier(store.layout.axID("slow_progress"))
            }
        }
        .padding(.horizontal)
        .padding(.bottom)
    }
}
