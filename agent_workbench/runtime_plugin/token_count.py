"""Optional exact tokenizer, otherwise conservative UTF-8 byte accounting."""
from pathlib import Path
from types import SimpleNamespace


class Tokenizer:
    @staticmethod
    def from_file(file):
        if Path(file).is_file():
            from tokenizers import Tokenizer as Native
            return Native.from_file(str(file))
        return ByteCounter()


class ByteCounter:
    def encode(self,text,add_special_tokens=False):
        offsets=[]
        for index,char in enumerate(text):offsets.extend([(index,index+1)]*len(char.encode('utf-8')))
        return SimpleNamespace(ids=list(range(len(offsets))),offsets=offsets)
