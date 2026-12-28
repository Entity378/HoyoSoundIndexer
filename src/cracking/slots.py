# A name is a head, a word and a tail around every word of it, and refilling the word's slot makes new names.


def iter_slots(name):
    words = name.lower().split("_")
    for i, word in enumerate(words):
        yield "_".join(words[:i]), word, "_".join(words[i + 1:])


def fill_slot(head, word, tail):
    return "_".join(part for part in (head, word, tail) if part)
