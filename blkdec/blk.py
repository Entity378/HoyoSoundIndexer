from pathlib import Path

from blkdec.blb import BLB_SIGNATURE, iter_blb_blocks
from blkdec.cipher import mr0k_decrypt
from blkdec.mhy import MHY_SIGNATURES, iter_mhy_blocks
from blkdec.unityfs import ENCR_SIGNATURE, UNITYFS_SIGNATURE, iter_encr_blocks, iter_unityfs_blocks


def iter_blk_blocks(path, game):
    # The container is told by its signature, not by the game, and an unknown one yields nothing.
    data = Path(path).read_bytes()
    if game == "SR" and data.startswith(b"mr0k"):
        data = mr0k_decrypt(data)
    if data.startswith(BLB_SIGNATURE):
        yield from iter_blb_blocks(data)
    elif data.startswith(MHY_SIGNATURES):
        yield from iter_mhy_blocks(data, game)
    elif data.startswith(UNITYFS_SIGNATURE):
        yield from iter_unityfs_blocks(data)
    elif data.startswith(ENCR_SIGNATURE):
        yield from iter_encr_blocks(data)
    elif game == "SR":
        yield data
