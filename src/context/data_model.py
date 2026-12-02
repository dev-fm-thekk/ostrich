"""
Normalized data structures for ui entities
"""

class Window:
    def __init__(self, name,window_id, process_id, atspi_raw, gdbus_raw):
        self.name = name
        self.window_id = window_id
        self.process_id = process_id
        self.atspi_raw = atspi_raw
        self.gdbus_raw = gdbus_raw
        

class Element:
    def __init__(self):
        pass