import data.constants as c

DAYS_PER_MONTH = 30
MONTHS_PER_YEAR = 12
DAYS_PER_YEAR = DAYS_PER_MONTH * MONTHS_PER_YEAR

class TimeHandler:
    def __init__(self, start_year=c.START_YEAR):
        self.day = c.DEFAULT_DAYS_PER_TURN
        self.month_index = 0
        self.year = max(c.START_YEAR, min(c.END_YEAR, start_year))
        self.total_turns = 0 # Turns started since the scenario began; a turn is days_per_turn days

        self.months = [
            "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December"
        ]

    @property
    def campaign_ended(self):
        return (self.year, self.month_index, self.day) >= (c.END_YEAR, MONTHS_PER_YEAR - 1, DAYS_PER_MONTH)

    def _date_index(self):
        return self.year * DAYS_PER_YEAR + self.month_index * DAYS_PER_MONTH + self.day - 1

    def next_day_starts_turn(self, days_per_turn):
        """True when tomorrow starts a turn. Turns start every days_per_turn
        days counted from the first of the year, so the 1st and 16th of each
        month with the default 15."""
        return (self._date_index() + 1) % days_per_turn == 0

    def next_day(self):
        """Advance one day, stopping on the last day of the campaign."""
        if self.campaign_ended:
            return
        self.year, day_of_year = divmod(self._date_index() + 1, DAYS_PER_YEAR)
        self.month_index, day = divmod(day_of_year, DAYS_PER_MONTH)
        self.day = day + 1

    def get_date_string(self):
        """Returns a formatted string for the UI."""
        month_name = self.months[self.month_index]
        return f"{self.day} {month_name}, {self.year} AD"
