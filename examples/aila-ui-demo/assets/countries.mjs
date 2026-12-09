const outcomes = ["cancelled", "invalid", "conflict", "unchanged", "saved", "missing"];

export function createCountryDirectory(seed, actions) {
    const start = Number(actions.countryScratchStart());
    const length = Number(actions.countryScratchLength());
    const candidate = start + length;
    const rows = new Map();
    const codes = new Set();

    function scalars(value, trim) {
        const characters = [...value];
        let first = 0;
        let end = characters.length;
        if (trim) {
            while (first < end && actions.countryWhitespace(BigInt(characters[first].codePointAt(0)))) first++;
            while (end > first && actions.countryWhitespace(BigInt(characters[end - 1].codePointAt(0)))) end--;
        }
        return characters.slice(first, end);
    }

    function write(value, offset) {
        const view = new DataView(actions.memory.buffer);
        for (const [index, character] of value.entries()) view.setBigInt64((offset + index) * 8, BigInt(character.codePointAt(0)), true);
    }

    function nameStatus(value) {
        const characters = scalars(value, false);
        if (characters.length > length) return -1n;
        write(characters, candidate);
        return actions.countryMemoryNameStatus(BigInt(characters.length));
    }

    function matches(value, queryLength) {
        const characters = scalars(value, false);
        if (characters.length > length) return false;
        write(characters, candidate);
        return actions.countryMemoryMatches(queryLength, BigInt(characters.length)) === 1n;
    }

    if (!Array.isArray(seed) || seed.length > Number(actions.countrySeedCapacity())) throw new RangeError("Invalid country seed");
    for (const { id, iso, name, region } of seed) {
        if (!Number.isInteger(id) || id < 1 || id > 2147483647 || rows.has(id) || typeof iso !== "string" || !/^[A-Z]{2}$/.test(iso)
            || codes.has(iso) || typeof name !== "string" || nameStatus(name) !== 1n
            || typeof region !== "string" || nameStatus(region) !== 1n) throw new TypeError("Invalid country seed row");
        codes.add(iso);
        rows.set(id, Object.freeze({ id, iso, name, region, revision: 1 }));
    }

    return Object.freeze({
        find(id) { return rows.get(id); },
        filter(query) {
            const characters = scalars(query, true);
            if (characters.length > length) return [];
            if (!characters.length) return [...rows.values()];
            write(characters, start);
            const count = BigInt(characters.length);
            return [...rows.values()].filter((row) => matches(row.name, count) || matches(row.iso, count) || matches(row.region, count));
        },
        save({ id, revision, value }, confirmed) {
            const row = rows.get(id);
            const cleaned = scalars(value, true).join("");
            const code = Number(actions.countrySave(BigInt(confirmed === true), BigInt(row !== undefined),
                BigInt(row?.revision === revision), nameStatus(value), BigInt(row?.name === cleaned)));
            const outcome = outcomes[code];
            if (!outcome) throw new RangeError("Unknown Aila country save outcome");
            if (outcome !== "saved") return { outcome, row };
            const next = Number(actions.countryRevision(BigInt(revision)));
            if (!next) throw new RangeError("Country revision exhausted");
            const saved = Object.freeze({ ...row, name: cleaned, revision: next });
            rows.set(id, saved);
            return { outcome, row: saved };
        },
    });
}
