#pragma once

#include <string>

/** Stan integracji cTrader pokazywany użytkownikowi. */
struct CTraderStatus {
    std::string environment;
    bool authorized = false;
    std::string accountLogin;
    std::string message;
};

/** Rachunek cTrader dostępny do wyboru. */
struct CTraderAccount {
    std::string id;
    std::string login;
    std::string brokerName;
    bool selected = false;
};
