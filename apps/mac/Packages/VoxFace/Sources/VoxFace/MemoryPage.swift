import SwiftUI
import VoxCore

/// Console > Memory (PRD §11.2, ADR-0020): what VoxOS remembers about the user's words. Learned phrases first
/// ("rahul" → Rahul Mehta, picked twice), then the people, clients and apps. Everything can be forgotten here;
/// the brain deletes it for good.
struct MemoryPage: View {
    let model: AppModel
    @State private var memory: MemoryResult?
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            if let m = memory, m.entities.isEmpty, m.phrases.isEmpty {
                EmptyPage(icon: "person.2", text: L10n.t("memory.empty"))
            } else if let m = memory {
                if !m.phrases.isEmpty {
                    Card(title: L10n.t("memory.learned")) {
                        ForEach(m.phrases, id: \.phrase) { p in
                            HStack(alignment: .firstTextBaseline, spacing: 10) {
                                Text("“\(p.phrase)”").font(Typo.mono(12.5))
                                Image(systemName: "arrow.right").foregroundStyle(Theme.muted).accessibilityHidden(true)
                                Text(p.entity).font(Typo.ui(13))
                                Spacer()
                                Text(
                                    p.learned
                                        ? String(format: L10n.t("memory.picks"), p.picks) : L10n.t("memory.learning")
                                )
                                .font(Typo.ui(12)).foregroundStyle(p.learned ? Theme.verified : Theme.muted)
                                forget { try await model.forgetMemory(phrase: p.phrase) }
                            }
                            .accessibilityElement(children: .combine)
                        }
                    }
                }
                Card(title: L10n.t("memory.entities")) {
                    ForEach(m.entities, id: \.id) { e in
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text(e.name).font(Typo.ui(13))
                            Text(e.kind).font(Typo.ui(11.5)).foregroundStyle(Theme.muted)
                            if !e.aliases.isEmpty {
                                Text(e.aliases.joined(separator: ", ")).font(Typo.ui(12)).foregroundStyle(Theme.muted)
                            }
                            if e.origin == "learned" {
                                Text(L10n.t("memory.learned_from_choice")).font(Typo.ui(11.5))
                                    .foregroundStyle(Theme.ion)
                            }
                            Spacer()
                            forget { try await model.forgetMemory(entityID: e.id) }
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
            }
            if let error { Text(error).font(Typo.ui(12)).foregroundStyle(Theme.stop) }
        }
        .task { await load { try await model.memory() } }
    }

    private func forget(_ action: @escaping () async throws -> MemoryResult) -> some View {
        Button(L10n.t("memory.forget")) { Task { await load(action) } }
            .buttonStyle(.borderless)
            .help(L10n.t("memory.forget_hint"))
            .accessibilityHint(L10n.t("memory.forget_hint"))
    }

    private func load(_ action: () async throws -> MemoryResult) async {
        do {
            let r = try await action()
            memory = r
            error = r.error
        } catch {
            self.error = "\(error)"
        }
    }
}
