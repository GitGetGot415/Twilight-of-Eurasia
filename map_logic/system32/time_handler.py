import data.constants as c

DAYS_PER_MONTH = 30
MONTHS_PER_YEAR = 12

class TimeHandler:
    def __init__(self, start_year=c.START_YEAR):
        self.day = c.DEFAULT_DAYS_PER_TURN
        self.month_index = 0
        self.year = max(c.START_YEAR, min(c.END_YEAR, start_year))
        self.total_turns = 0 # Track turns since the scenario started
        
        self.months = [
            "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December"
        ]

    @property
    def campaign_ended(self):
        return (self.year, self.month_index, self.day) >= (c.END_YEAR, MONTHS_PER_YEAR - 1, DAYS_PER_MONTH)

    def process_time(self, amount=15):
        """Advance one turn, stopping on the last day of the campaign."""
        if self.campaign_ended:
            return
        days_per_year = DAYS_PER_MONTH * MONTHS_PER_YEAR
        date = self.year * days_per_year + self.month_index * DAYS_PER_MONTH + self.day - 1
        last_day = (c.END_YEAR + 1) * days_per_year - 1
        self.year, day_of_year = divmod(min(date + amount, last_day), days_per_year)
        self.month_index, day = divmod(day_of_year, DAYS_PER_MONTH)
        self.day = day + 1
        self.total_turns += 1

    def get_date_string(self):
        """Returns a formatted string for the UI."""
        month_name = self.months[self.month_index]
        return f"{self.day} {month_name}, {self.year} AD"
