# JSON encoding for AILTR reports. The input records come from the compiler's
# replay instrumentation, independently from the terminal presentation.
function quote(value,    result, index_, character, code) {
    result = "\""
    for (index_ = 1; index_ <= length(value); index_++) {
        character = substr(value, index_, 1)
        if (character == "\"" || character == "\\") result = result "\\" character
        else if (character in control) result = result control[character]
        else result = result character
    }
    return result "\""
}

function version(side,    source, line, comma, fields) {
    source = directory "/" side ".err"
    printf "{\"records\":["
    comma = ""
    while ((getline line < source) > 0) {
        split(line, fields, "\t")
        if ((fields[1] == "AILSTATE" || fields[1] == "AILOBS") && fields[2] + 0 == event) {
            printf "%s%s", comma, quote(line)
            comma = ","
        }
    }
    close(source)
    printf "]}"
}

function properties(    source, line, fields, comma, name) {
    source = directory "/property.err"
    printf "["
    comma = ""
    while ((getline line < source) > 0) {
        split(line, fields, "\t")
        if (fields[1] != "AILPROPERTY") continue
        name = fields[7]
        if (fields[6] != "") name = fields[6] "::" name
        printf "%s{\"version\":\"candidate\",\"declaredBy\":\"baseline\",\"name\":%s,\"status\":%s,\"event\":%d}", comma, quote(name), quote(fields[4]), fields[2] + 0
        comma = ","
    }
    close(source)
    printf "]"
}

BEGIN {
    for (i = 1; i < 32; i++) control[sprintf("%c", i)] = sprintf("\\u%04x", i)
    directory = ENVIRON["AILANG_REPORT_DIRECTORY"]
    if (mode == "error") {
        error = ""
        while ((getline line < (directory "/compare.stderr")) > 0) {
            if (length(error) >= 16384) break
            error = error (error == "" ? "" : "\n") line
        }
        if (error == "") error = "AILang compare could not complete"
        printf "{\"schemaVersion\":1,\"outcome\":\"error\",\"firstDifference\":null,\"properties\":[],\"error\":{\"message\":%s}}\n", quote(error)
        exit
    }
    event = ENVIRON["AILANG_REPORT_EVENT"] + 0
    boundary = ENVIRON["AILANG_REPORT_BOUNDARY"] + 0
    outputChanged = ENVIRON["AILANG_REPORT_OUTPUT"] == "1"
    contractsChanged = ENVIRON["AILANG_REPORT_CONTRACTS"] == "1"
    printf "{\"schemaVersion\":1,\"traceFormat\":\"ailtr\",\"outcome\":\"%s\",", (event > 0 || outputChanged ? "different" : "same")
    printf "\"contractsChanged\":%s,\"stdoutChanged\":%s,\"firstDifference\":", (contractsChanged ? "true" : "false"), (outputChanged ? "true" : "false")
    if (event <= 0) printf "null"
    else {
        printf "{\"event\":%d,\"input\":null,\"prefixBytes\":%d,\"baseline\":", event, boundary
        version("baseline")
        printf ",\"candidate\":"
        version("candidate")
        printf "}"
    }
    printf ",\"properties\":"
    properties()
    printf "}\n"
}
