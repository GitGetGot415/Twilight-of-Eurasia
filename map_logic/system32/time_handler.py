import data.constants as c

DAYS_PER_MONTH = 30
MONTHS_PER_YEAR = 12
DAYS_PER_YEAR = DAYS_PER_MONTH * MONTHS_PER_YEAR
HOURS_PER_DAY = 24

class TimeHandler:
    def __init__(self, start_year=c.START_YEAR):
        self.hour = 0
        self.day = 1
        self.month_index = 0
        self.year = max(c.START_YEAR, start_year)
        self.elapsed_days = 0 # Days passed since the scenario began

        self.months = [
            "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December"
        ]

    def _date_index(self):
        return self.year * DAYS_PER_YEAR + self.month_index * DAYS_PER_MONTH + self.day - 1

    def day_number(self):
        """Today as a count of days, for telling how many days lie between two dates."""
        return self._date_index()

    def next_day(self):
        """Advance to midnight of the next day."""
        self.hour = 0
        self.year, day_of_year = divmod(self._date_index() + 1, DAYS_PER_YEAR)
        self.month_index, day = divmod(day_of_year, DAYS_PER_MONTH)
        self.day = day + 1
        self.elapsed_days += 1

    def _format_date(self, date_index):
        year, day_of_year = divmod(date_index, DAYS_PER_YEAR)
        month_index, day = divmod(day_of_year, DAYS_PER_MONTH)
        return f"{day + 1} {self.months[month_index][:3]} {year}"

    def date_string_in_days(self, days):
        """Calendar date string `days` days from the current date."""
        return self._format_date(self._date_index() + max(0, int(days)))

    def get_date_string(self):
        """Returns a formatted string for the UI."""
        return self._format_date(self._date_index())

    def get_time_string(self):
        return f"{self.hour:02d}:00"
