#include "NavigationHistory.h"

void NavigationHistory::push(const ViewLocation& location) {
    if (stack_.size() >= maxDepth_) {
        // Usuwamy najstarszy wpis, aby zachować najświeższy kontekst.
        stack_.erase(stack_.begin());
    }
    stack_.push_back(location);
}

bool NavigationHistory::pop(ViewLocation& location) {
    if (stack_.empty()) {
        return false;
    }
    location = stack_.back();
    stack_.pop_back();
    return true;
}

bool NavigationHistory::empty() const {
    return stack_.empty();
}

void NavigationHistory::clear() {
    stack_.clear();
}

std::size_t NavigationHistory::size() const {
    return stack_.size();
}
