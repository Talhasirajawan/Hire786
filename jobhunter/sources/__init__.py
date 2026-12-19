"""Job sources. SOURCES maps the config key (`sources.<name>` in config.yaml) to the source object.
apis.py: JSON APIs | scrapers.py: HTML search pages (LinkedIn, StepStone, XING, EnglishJobs) | ats.py: company career
feeds from companies/*.yaml and the boards discover.py found (keys "ats_<platform>").
To add a source: subclass core.Source in apis.py or scrapers.py, add it below and to config.yaml."""
from .apis import Adzuna, Arbeitnow, Bundesagentur, Jooble
from .scrapers import EnglishJobs, LinkedIn, StepStone, Xing
from .ats import ATSPlatformSource

SOURCES = {s.name: s for s in (Bundesagentur(), Arbeitnow(), Adzuna(), Jooble(), LinkedIn(), StepStone(), Xing(),
                               EnglishJobs())}
SOURCES.update({f"ats_{kind}": ATSPlatformSource(kind) for kind in
                ("greenhouse", "lever", "personio", "smartrecruiters", "ashby", "recruitee")})
