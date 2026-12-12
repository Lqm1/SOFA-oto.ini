import pyopenjtalk
from modules.g2p import DictionaryG2P


class PyOpenJTalkG2P(DictionaryG2P):
    def __init__(self, graphemes):
        self.set_in_format("lab")
        self.dictionary = {}
        for grapheme in dict.fromkeys(graphemes):
            if grapheme == "SP":
                continue
            phones = pyopenjtalk.g2p(grapheme, join=False)
            if phones:
                self.dictionary[grapheme] = phones
