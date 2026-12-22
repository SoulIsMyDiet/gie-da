#include "HttpOrderStore.h"

#include "OrderEvents.h"
#include "RealTradingClient.h"

bool HttpOrderStore::claim(
    std::uint64_t proposalId, const std::string& amountPln,
    std::string& error) {
    return RealTradingClient::claimProposal(proposalId, amountPln, error);
}

bool HttpOrderStore::createOrder(
    const NewOrderRecord& order, std::string& error) {
    return RealTradingClient::createOrder(order, error);
}

bool HttpOrderStore::setOrderStatus(
    const std::string& orderRef, const std::string& status,
    const std::string& note, std::string& error) {
    OrderStatusEvent event;
    event.orderRef = orderRef;
    event.status = status;
    event.error = note;
    return RealTradingClient::updateOrderStatus(event, error);
}

bool HttpOrderStore::finish(
    std::uint64_t proposalId, bool ordered, const std::string& note,
    std::string& error) {
    return RealTradingClient::finishProposal(
        proposalId, ordered, note, error);
}
