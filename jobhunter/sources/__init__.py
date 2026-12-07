from jobhunter.sources.aggregators import Adzuna, Jooble
from jobhunter.sources.ats import Ashby, Greenhouse, Lever, SmartRecruiters
from jobhunter.sources.gmail_alerts import GmailAlerts
from jobhunter.sources.keka import Keka
from jobhunter.sources.workday import Workday

ALL_SOURCES = {cls.name: cls for cls in
               (Greenhouse, Lever, Ashby, SmartRecruiters, Workday, Keka, Adzuna, Jooble, GmailAlerts)}
