import Foundation
import StoreKit

/// Device slots: how many receivers the broadcaster may hold open at once.
///
/// Three are free. A single non-consumable unlocks three more, permanently and
/// across devices on the same Apple ID.
@MainActor
final class SlotStore: ObservableObject {
    static let extraSlotsProductID = "com.jameskinsman.btgamepadcore.slots3"
    static let freeSlots = 3
    static let slotsPerPurchase = 3

    @Published private(set) var product: Product?
    @Published private(set) var hasExtraSlots = false
    @Published private(set) var purchaseInFlight = false
    @Published private(set) var restoreInFlight = false
    @Published var lastError: String?

    var slotLimit: Int {
        Self.freeSlots + (hasExtraSlots ? Self.slotsPerPurchase : 0)
    }

    /// Display price straight from StoreKit, never hardcoded — the actual
    /// charge is localized per storefront and "$2.99" is only correct in the US.
    var priceText: String { product?.displayPrice ?? "…" }

    private var updates: Task<Void, Never>?

    init() {
        // Must be running before any purchase so Ask-to-Buy approvals and
        // purchases made on another device still land.
        updates = Task { [weak self] in
            for await result in Transaction.updates {
                await self?.absorb(result)
            }
        }
    }

    func load() async {
        await refreshEntitlements()
        do {
            let found = try await Product.products(for: [Self.extraSlotsProductID])
            product = found.first
        } catch {
            lastError = "Could not reach the App Store: \(error.localizedDescription)"
        }
    }

    func purchase() async {
        guard let product, !purchaseInFlight else { return }
        purchaseInFlight = true
        defer { purchaseInFlight = false }

        do {
            switch try await product.purchase() {
            case .success(let verification):
                await absorb(verification)
            case .userCancelled:
                break
            case .pending:
                lastError = "Purchase is pending approval."
            @unknown default:
                break
            }
        } catch {
            lastError = error.localizedDescription
        }
    }

    /// Required by App Review for any non-consumable, and the genuine fix for a
    /// reinstall or a second device.
    func restore() async {
        guard !restoreInFlight else { return }
        restoreInFlight = true
        defer { restoreInFlight = false }

        do {
            try await AppStore.sync()
            await refreshEntitlements()
            if !hasExtraSlots {
                lastError = "No previous purchase found on this Apple ID."
            }
        } catch {
            lastError = error.localizedDescription
        }
    }

    private func refreshEntitlements() async {
        var entitled = false
        for await result in Transaction.currentEntitlements {
            guard case .verified(let transaction) = result else { continue }
            if transaction.productID == Self.extraSlotsProductID,
               transaction.revocationDate == nil {
                entitled = true
            }
        }
        hasExtraSlots = entitled
    }

    private func absorb(_ result: VerificationResult<Transaction>) async {
        // An unverified transaction failed StoreKit's signature check; ignore it
        // rather than granting anything on a forged receipt.
        guard case .verified(let transaction) = result else { return }

        if transaction.productID == Self.extraSlotsProductID {
            hasExtraSlots = transaction.revocationDate == nil
        }
        // Unfinished transactions are replayed forever; finish exactly once.
        await transaction.finish()
    }
}
