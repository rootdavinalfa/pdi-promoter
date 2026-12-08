from __future__ import annotations

from pathlib import Path

# Callers pass XML-ready text (the plan's own snippets use "A &amp; B"),
# so the builders insert values verbatim and never re-escape them.


def _element(indent, tag, value):
    if value == "":
        return [" " * indent + "<%s/>" % tag]
    return [" " * indent + "<%s>%s</%s>" % (tag, value, tag)]


def _join(lines, crlf):
    return "".join(line + ("\r\n" if crlf else "\n") for line in lines).encode("utf-8")


def _connection_lines(name, host="10.23.30.74", db="cinnamon", type_="MYSQL",
                      port="3306", password="Encrypted 2be98afc", attrs=()):
    lines = [
        "  <connection>",
        "    <name>%s</name>" % name,
        "    <server>%s</server>" % host,
        "    <type>%s</type>" % type_,
        "    <access>Native</access>",
        "    <database>%s</database>" % db,
        "    <port>%s</port>" % port,
        "    <username>appcnndev</username>",
        "    <password>%s</password>" % password,
        "    <servername/>",
        "    <data_tablespace/>",
        "    <index_tablespace/>",
    ]
    pairs = list(attrs)
    if not pairs:
        lines.append("    <attributes/>")
    else:
        lines.append("    <attributes>")
        for code, value in pairs:
            lines.append("      <attribute>")
            lines.append("        <code>%s</code>" % code)
            lines.append("        <attribute>%s</attribute>" % value)
            lines.append("      </attribute>")
        lines.append("    </attributes>")
    lines.append("  </connection>")
    return lines


def connection_block(name, host="10.23.30.74", db="cinnamon", type_="MYSQL",
                     port="3306", password="Encrypted 2be98afc", attrs=()):
    """A definition shaped like a source span: starts at '<connection>', no trailing newline."""
    lines = _connection_lines(name, host, db, type_, port, password, attrs)
    lines[0] = lines[0][2:]
    return "\n".join(lines).encode("utf-8")


def _step_lines(index, name, type_, connection, sql, cdata):
    lines = [
        "  <step>",
        "    <name>%s</name>" % name,
        "    <type>%s</type>" % type_,
        "    <description/>",
        "    <distribute>Y</distribute>",
        "    <custom_distribution/>",
        "    <copies>1</copies>",
        "    <partitioning>",
        "      <method>none</method>",
        "      <schema_name/>",
        "    </partitioning>",
    ]
    if connection:
        lines.append("    <connection>%s</connection>" % connection)
    else:
        lines.append("    <connection/>")
    if sql is not None:
        if cdata:
            lines.append("    <sql><![CDATA[%s]]></sql>" % sql)
        else:
            lines.append("    <sql>%s</sql>" % sql)
        lines.append("    <limit>0</limit>")
    lines.extend([
        "    <GUI>",
        "      <xloc>%d</xloc>" % (80 + 64 * index),
        "      <yloc>80</yloc>",
        "      <draw>Y</draw>",
        "    </GUI>",
        "  </step>",
    ])
    return lines


def _trans_lines(name, directory, connections, steps, cdata, sql):
    lines = [
        "  <info>",
        "    <name>%s</name>" % name,
        "    <description/>",
        "    <extended_description/>",
        "    <trans_version/>",
        "    <trans_type>Normal</trans_type>",
        "    <trans_status>0</trans_status>",
        "    <directory>%s</directory>" % directory,
        "    <parameters>",
        "    </parameters>",
        "  </info>",
        "  <notepads>",
        "  </notepads>",
    ]
    for conn_name, conn_host in connections:
        lines.extend(_connection_lines(conn_name, conn_host))
    lines.append("  <order>")
    for i in range(max(len(steps) - 1, 0)):
        lines.extend([
            "    <hop>",
            "      <from>%s</from>" % steps[i][0],
            "      <to>%s</to>" % steps[i + 1][0],
            "      <enabled>Y</enabled>",
            "    </hop>",
        ])
    lines.append("  </order>")
    sql_text = sql
    if sql_text is None and cdata:
        sql_text = "SELECT 1 FROM t"
    for index, (step_name, step_type, step_conn) in enumerate(steps):
        lines.extend(_step_lines(index, step_name, step_type, step_conn,
                                 sql_text if index == 0 else None, cdata))
    if sql_text is not None and not steps:
        lines.extend(_step_lines(0, "SQL", "TableInput", "", sql_text, cdata))
    lines.extend([
        "  <step_error_handling>",
        "  </step_error_handling>",
        "  <slave-step-copy-partition-distribution/>",
        "  <slave_transformation>N</slave_transformation>",
    ])
    return lines


def trans_xml(name="T1", directory="/d", connections=(), steps=(), cdata=False, crlf=False, sql=None):
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<transformation>"]
    lines.extend(_trans_lines(name, directory, connections, steps, cdata, sql))
    lines.append("</transformation>")
    return _join(lines, crlf)


def _start_entry_lines():
    return [
        "    <entry>",
        "      <name>Start</name>",
        "      <description/>",
        "      <type>SPECIAL</type>",
        "      <start>Y</start>",
        "      <dummy>N</dummy>",
        "      <repeat>N</repeat>",
        "      <schedulerType>0</schedulerType>",
        "      <intervalSeconds>60</intervalSeconds>",
        "      <intervalMinutes>0</intervalMinutes>",
        "      <hour>12</hour>",
        "      <minutes>0</minutes>",
        "      <weekDay>1</weekDay>",
        "      <DayOfMonth>1</DayOfMonth>",
        "      <parallel>N</parallel>",
        "      <draw>Y</draw>",
        "      <nr>0</nr>",
        "      <xloc>80</xloc>",
        "      <yloc>80</yloc>",
        "    </entry>",
    ]


def _entry_lines(entry):
    lines = ["    <entry>"]
    ordered = ([(k, v) for k, v in entry.items() if k == "name"]
               + [(k, v) for k, v in entry.items() if k != "name"])
    for key, value in ordered:
        lines.extend(_element(6, key, value))
    lines.append("    </entry>")
    return lines


def _job_lines(name, directory, connections, entries):
    lines = [
        "  <name>%s</name>" % name,
        "  <description/>",
        "  <extended_description/>",
        "  <job_version/>",
        "  <job_status>0</job_status>",
        "  <directory>%s</directory>" % directory,
        "  <created_user>-</created_user>",
        "  <created_date>2021/10/12 09:44:23.000</created_date>",
        "  <modified_user>admin</modified_user>",
        "  <modified_date>2024/06/25 08:50:20.581</modified_date>",
        "  <parameters>",
        "  </parameters>",
    ]
    for conn_name, conn_host in connections:
        lines.extend(_connection_lines(conn_name, conn_host))
    lines.append("  <entries>")
    lines.extend(_start_entry_lines())
    for entry in entries:
        lines.extend(_entry_lines(dict(entry)))
    lines.append("  </entries>")
    lines.append("  <hops>")
    for entry in entries:
        if entry.get("type") in ("SUCCESS", "SPECIAL", "ABORT"):
            continue
        lines.extend([
            "    <hop>",
            "      <from>Start</from>",
            "      <to>%s</to>" % entry.get("name", ""),
            "      <from_nr>0</from_nr>",
            "      <to_nr>0</to_nr>",
            "      <enabled>Y</enabled>",
            "      <evaluation>Y</evaluation>",
            "      <unconditional>N</unconditional>",
            "    </hop>",
        ])
    lines.append("  </hops>")
    return lines


def job_xml(name="J1", directory="/d", connections=(), entries=(), crlf=False):
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<job>"]
    lines.extend(_job_lines(name, directory, connections, entries))
    lines.append("</job>")
    return _join(lines, crlf)


def repo_xml(transformations=(), jobs=()):
    def artifact_text(item, builder):
        data = builder(**item) if isinstance(item, dict) else item
        text = data.decode("utf-8")
        if text.startswith("<?xml"):
            text = text.split("?>", 1)[1].lstrip("\r\n")
        return text

    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n', "<repository>\n", "<transformations>\n"]
    for item in transformations:
        parts.append(artifact_text(item, trans_xml))
    parts.append("</transformations>\n<jobs>\n")
    for item in jobs:
        parts.append(artifact_text(item, job_xml))
    parts.append("</jobs>\n</repository>\n")
    return "".join(parts).encode("utf-8")


def write(tmp: Path, name: str, data: bytes) -> Path:
    path = Path(tmp) / name
    path.write_bytes(data)
    return path
