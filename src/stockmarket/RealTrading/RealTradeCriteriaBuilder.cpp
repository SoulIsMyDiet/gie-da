#include "RealTradeCriteriaBuilder.h"

#include <algorithm>

namespace {

/**
 * Zwraca wartości bez pustych tekstów i duplikatów (zachowuje kolejność).
 */
std::vector<std::string> uniqueNonEmpty(const std::vector<std::string>& values) {
    std::vector<std::string> result;
    for (const std::string& value : values) {
        if (!value.empty() &&
            std::find(result.begin(), result.end(), value) == result.end()) {
            result.push_back(value);
        }
    }
    return result;
}

} // namespace

void RealTradeCriteriaBuilder::load(
    const std::map<std::string, std::vector<std::string>>& criteria) {
    groups_.clear();
    for (const auto& [column, values] : criteria) {
        setGroup(column, values);
    }
}

bool RealTradeCriteriaBuilder::setGroup(
    const std::string& column, std::vector<std::string> values) {
    std::vector<std::string> cleaned = uniqueNonEmpty(values);
    if (column.empty() || cleaned.empty()) {
        return false;
    }
    for (RealTradeCriteriaGroup& group : groups_) {
        if (group.column == column) {
            group.values = std::move(cleaned);
            return true;
        }
    }
    groups_.push_back({column, std::move(cleaned)});
    return true;
}

bool RealTradeCriteriaBuilder::removeGroup(const std::string& column) {
    const auto found = std::find_if(
        groups_.begin(), groups_.end(),
        [&column](const RealTradeCriteriaGroup& group) {
            return group.column == column;
        });
    if (found == groups_.end()) {
        return false;
    }
    groups_.erase(found);
    return true;
}

const RealTradeCriteriaGroup* RealTradeCriteriaBuilder::findGroup(
    const std::string& column) const {
    for (const RealTradeCriteriaGroup& group : groups_) {
        if (group.column == column) {
            return &group;
        }
    }
    return nullptr;
}

std::map<std::string, std::vector<std::string>>
RealTradeCriteriaBuilder::toCriteria() const {
    std::map<std::string, std::vector<std::string>> criteria;
    for (const RealTradeCriteriaGroup& group : groups_) {
        criteria[group.column] = group.values;
    }
    return criteria;
}

std::string RealTradeCriteriaBuilder::describeGroup(
    const RealTradeCriteriaGroup& group,
    const ColumnLabelProvider& columnLabel,
    const ValueLabelProvider& valueLabel) {
    std::string text = columnLabel(group.column) + " = ";
    for (std::size_t index = 0; index < group.values.size(); ++index) {
        if (index > 0) {
            text += " LUB ";
        }
        text += valueLabel(group.column, group.values[index]);
    }
    return text;
}
