"""Scheduled public feed refresh. Authorization is the first handler operation."""
from api._live.cron import CronHandler, require_cron


class handler(CronHandler):
    feeds = ('usgs', 'nws', 'faa_nas')

    def do_GET(self):
        if not require_cron(self):
            return
        self.run_refresh()
