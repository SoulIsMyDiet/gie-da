#pragma once

#include <functional>
#include <map>
#include <string>
#include <vector>

/**
 * Pojedyncza grupa kryteriów filtra: jedna kolumna i jej wybrane wartości.
 * Wartości w obrębie grupy są łączone operatorem LUB (OR).
 */
struct RealTradeCriteriaGroup {
    std::string column;
    std::vector<std::string> values;
};

/**
 * Buduje listę grup kryteriów filtra rzeczywistych transakcji (Backend).
 *
 * Zasady logiczne (takie same jak w bazie i w API):
 *  - wartości w jednej grupie (kolumnie) łączy LUB (OR),
 *  - kolejne grupy (kolumny) łączy zawsze I (AND).
 *
 * Format zapisu to mapa „kolumna -> wartości”, więc każda kolumna może mieć
 * tylko jedną grupę. Ponowne dodanie kolumny zastępuje jej poprzednie wartości.
 * Dzięki temu stare zapisane filtry działają bez żadnej migracji.
 */
class RealTradeCriteriaBuilder {
public:
    // Zamienia klucz kolumny lub wartość na tekst czytelny dla użytkownika.
    using ColumnLabelProvider = std::function<std::string(const std::string&)>;
    using ValueLabelProvider = std::function<std::string(
        const std::string& column, const std::string& value)>;

    /**
     * Wczytuje kryteria istniejącego filtra (grupy puste są pomijane).
     * Dotychczasowa zawartość zostaje zastąpiona.
     */
    void load(const std::map<std::string, std::vector<std::string>>& criteria);

    /**
     * Dodaje grupę albo zastępuje grupę tej samej kolumny.
     * Powtórzone wartości są usuwane, kolejność pierwszych wystąpień zostaje.
     * @param column Klucz kolumny; nie może być pusty.
     * @param values Wybrane wartości; muszą zawierać co najmniej jedną
     *        niepustą wartość.
     * @return false, gdy kolumna lub wartości są puste (nic się nie zmienia).
     */
    bool setGroup(const std::string& column, std::vector<std::string> values);

    /**
     * Usuwa grupę wskazanej kolumny.
     * @return false, gdy takiej grupy nie było.
     */
    bool removeGroup(const std::string& column);

    /**
     * Zwraca wartości grupy albo nullptr, gdy kolumna nie została dodana.
     */
    const RealTradeCriteriaGroup* findGroup(const std::string& column) const;

    const std::vector<RealTradeCriteriaGroup>& groups() const { return groups_; }
    bool empty() const { return groups_.empty(); }

    /**
     * Zwraca kryteria w formacie przechowywanym w filtrze i bazie.
     */
    std::map<std::string, std::vector<std::string>> toCriteria() const;

    /**
     * Opisuje jedną grupę, np. „Instrument = EUR/USD LUB USD/JPY”.
     */
    static std::string describeGroup(
        const RealTradeCriteriaGroup& group,
        const ColumnLabelProvider& columnLabel,
        const ValueLabelProvider& valueLabel);

private:
    std::vector<RealTradeCriteriaGroup> groups_;
};
