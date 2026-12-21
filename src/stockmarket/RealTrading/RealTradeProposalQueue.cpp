#include "RealTradeProposalQueue.h"

bool RealTradeProposalQueue::push(const RealTradeProposal& proposal) {
    if (!knownIds_.insert(proposal.id).second) {
        return false;
    }
    if (!current_) {
        current_ = proposal;
    } else {
        waiting_.push_back(proposal);
    }
    return true;
}

const std::optional<RealTradeProposal>& RealTradeProposalQueue::current() const {
    return current_;
}

bool RealTradeProposalQueue::hasCurrent() const {
    return current_.has_value();
}

bool RealTradeProposalQueue::finishCurrent() {
    if (waiting_.empty()) {
        current_.reset();
        return false;
    }
    current_ = std::move(waiting_.front());
    waiting_.pop_front();
    return true;
}

std::size_t RealTradeProposalQueue::waitingCount() const {
    return waiting_.size();
}
