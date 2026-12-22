import re
import yaml

class Q(yaml.SafeDumper):
    pass


def _str(d, s):
    if re.fullmatch(r"\d{1,2}:\d{2}", s):
        return d.represent_scalar("tag:yaml.org,2002:str", s, style='"')
    if "\n" in s:
        return d.represent_scalar("tag:yaml.org,2002:str", s, style="|")
    return d.represent_scalar("tag:yaml.org,2002:str", s)


Q.add_representer(str, _str)


def dump(obj, path):
    path.write_text(yaml.dump(obj, Dumper=Q, sort_keys=False, allow_unicode=True, width=1000))


