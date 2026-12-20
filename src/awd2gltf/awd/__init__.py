"""Reading Away3D AWD2 files."""
from .model import CHANNELS, Geometry, Material, Node, Scene, SubGeometry, Texture, VertexClip
from .parser import parse, read, sniff

__all__ = ["CHANNELS", "Geometry", "Material", "Node", "Scene", "SubGeometry",
           "Texture", "VertexClip", "parse", "read", "sniff"]
