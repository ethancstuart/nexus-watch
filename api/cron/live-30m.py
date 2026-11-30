"""Scheduled public feed refresh. Authorization is the first handler operation."""
from api._live.cron import CronHandler


class handler(CronHandler):
    feeds = ('usgs', 'nws', 'faa_nas')
