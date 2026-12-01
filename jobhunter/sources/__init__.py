"""Job sources. SOURCES maps the config key (`sources.<name>` in config.yaml) to the source object.
apis.py: JSON APIs | scrapers.py: HTML search pages | ats.py: company career feeds from companies/*.yaml (keys "ats_<platform>"). englishjobs.py: EnglishJobs.de pages.
To add a source: subclass core.Source in apis.py or scrapers.py, add it below and to config.yaml."""
from .apis import Adzuna, Arbeitnow, Bundesagentur, Himalayas, Jobicy, Jooble, Remotive
from .scrapers import LinkedIn, StepStone, Xing
from .englishjobs import EnglishJobs
from .ats import ATSPlatformSource

SOURCES = {s.name: s for s in (Bundesagentur(), Arbeitnow(), Adzuna(), Jooble(), LinkedIn(), StepStone(), Xing(),
                               Remotive(), Jobicy(), Himalayas(), EnglishJobs())}
SOURCES.update({f"ats_{kind}": ATSPlatformSource(kind) for kind in
                ("greenhouse", "lever", "ashby", "personio", "smartrecruiters", "recruitee", "workable", "breezy")})
