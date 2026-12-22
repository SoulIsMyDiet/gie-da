#pragma once

#include "TradingPorts.h"

/**
 * Adapter magazynu zleceń oparty o lokalne API (Backend).
 * Tłumaczy interfejs OrderStore na wywołania RealTradingClient, dzięki czemu
 * serwis zatwierdzania nie zna szczegółów HTTP.
 */
class HttpOrderStore : public OrderStore {
public:
    bool claim(
        std::uint64_t proposalId, const std::string& amountPln,
        std::string& error) override;
    bool createOrder(
        const NewOrderRecord& order, std::string& error) override;
    bool setOrderStatus(
        const std::string& orderRef, const std::string& status,
        const std::string& note, std::string& error) override;
    bool finish(
        std::uint64_t proposalId, bool ordered, const std::string& note,
        std::string& error) override;
};
