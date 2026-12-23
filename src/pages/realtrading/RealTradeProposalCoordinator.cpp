#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "RealTradeProposalCoordinator.h"
#include "RealTradingClient.h"
#include "AudioSignal.h"
#include "ErrorLogger.h"

#include <chrono>
#include <exception>

namespace {

// Odpytywanie lokalnego API nie zużywa kredytów zewnętrznych (tylko MySQL).
constexpr std::chrono::seconds pollInterval{3};

} // namespace

RealTradeProposalCoordinator::~RealTradeProposalCoordinator() {
    stop();
}

bool RealTradeProposalCoordinator::start(
    HINSTANCE instance, HWND mainWindow, UINT arrivedMessage,
    QuoteProvider quoteProvider, ApprovalHandler approvalHandler,
    EnvironmentDescriber describeEnvironment) {
    if (worker_.joinable()) {
        return true;
    }
    instance_ = instance;
    mainWindow_ = mainWindow;
    arrivedMessage_ = arrivedMessage;
    approvalHandler_ = std::move(approvalHandler);

    RealTradeProposalDialog::Callbacks callbacks;
    if (approvalHandler_) {
        callbacks.approve = [this](const ApprovalRequest& request) {
            const ApprovalResult result = approvalHandler_(request);
            if (result.accepted) {
                advance();
            }
            return result;
        };
    }
    callbacks.describeEnvironment = std::move(describeEnvironment);
    callbacks.decline = [this](const RealTradeProposal& proposal) {
        handleDecline(proposal);
    };
    dialog_.configure(
        instance_, mainWindow_, std::move(quoteProvider),
        std::move(callbacks));

    stopRequested_ = false;
    try {
        worker_ = std::thread([this] { pollLoop(); });
    } catch (const std::system_error& error) {
        ErrorLogger::error(
            std::string("Nie udało się uruchomić odpytywania propozycji: ") +
            error.what());
        return false;
    }
    return true;
}

void RealTradeProposalCoordinator::stop() {
    {
        const std::lock_guard<std::mutex> lock(mutex_);
        stopRequested_ = true;
    }
    wakeUp_.notify_all();
    if (worker_.joinable()) {
        worker_.join();
    }
    dialog_.destroy();
}

void RealTradeProposalCoordinator::pollLoop() {
    std::string lastError;
    while (true) {
        std::vector<RealTradeProposal> fetched;
        std::string error;
        const bool ok =
            RealTradingClient::fetchPendingProposals(fetched, error);
        // Logujemy tylko zmianę błędu, aby niedostępne API nie zapełniło logu
        // wpisem co kilka sekund.
        if (!ok && error != lastError) {
            ErrorLogger::error("Propozycje rzeczywistego handlu: " + error);
        }
        lastError = ok ? std::string() : error;

        std::vector<RealTradeProposal> confirmed;
        for (const RealTradeProposal& proposal : fetched) {
            std::string markError;
            // Znacznik „pokazana” zapewnia, że ta sama propozycja nie trafi
            // do okna drugi raz (także przy drugim uruchomionym programie).
            if (RealTradingClient::markProposalPresented(
                    proposal.id, markError)) {
                confirmed.push_back(proposal);
            }
        }
        if (!confirmed.empty()) {
            {
                const std::lock_guard<std::mutex> lock(mutex_);
                arrived_.insert(
                    arrived_.end(), confirmed.begin(), confirmed.end());
            }
            PostMessageW(mainWindow_, arrivedMessage_, 0, 0);
        }

        std::unique_lock<std::mutex> lock(mutex_);
        if (wakeUp_.wait_for(lock, pollInterval, [this] {
                return stopRequested_;
            })) {
            return;
        }
    }
}

void RealTradeProposalCoordinator::onProposalsArrived() {
    std::vector<RealTradeProposal> received;
    {
        const std::lock_guard<std::mutex> lock(mutex_);
        received.swap(arrived_);
    }
    bool added = false;
    for (const RealTradeProposal& proposal : received) {
        const bool wasIdle = !queue_.hasCurrent();
        if (!queue_.push(proposal)) {
            continue;
        }
        added = true;
        if (wasIdle) {
            if (!dialog_.show(*queue_.current(), queue_.waitingCount())) {
                ErrorLogger::error(
                    "Nie udało się pokazać okna propozycji transakcji.");
            }
        } else {
            // Okno jest zajęte – nowa propozycja czeka w kolejce.
            dialog_.setWaitingCount(queue_.waitingCount());
        }
    }
    if (added) {
        AudioSignal::playTradeProposal();
    }
}

void RealTradeProposalCoordinator::handleDecline(
    const RealTradeProposal& proposal) {
    std::string error;
    if (!RealTradingClient::declineProposal(
            proposal.id, "Odrzucono w oknie propozycji.", error)) {
        // Odrzucenie jest bezpieczne (nic nie jest wysyłane), więc okno i tak
        // zamykamy, ale informujemy, że historia nie została zapisana.
        ErrorLogger::error(
            "Nie zapisano odrzucenia propozycji " +
            std::to_string(proposal.id) + ": " + error);
        MessageBoxW(
            mainWindow_,
            L"Propozycja została odrzucona i żadne zlecenie nie zostało "
            L"wysłane, ale nie udało się zapisać odrzucenia w historii.",
            L"Rzeczywisty handel", MB_ICONWARNING);
    }
    advance();
}

void RealTradeProposalCoordinator::advance() {
    if (queue_.finishCurrent()) {
        dialog_.show(*queue_.current(), queue_.waitingCount());
    } else {
        dialog_.hide();
    }
}
