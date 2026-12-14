from src.services.TrayService import argb_pixmap


def test_argb_pixmap_moves_alpha_first():
    assert argb_pixmap(bytes([1, 2, 3, 4, 5, 6, 7, 8])) == bytes([4, 1, 2, 3, 8, 5, 6, 7])
