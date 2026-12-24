# frozen_string_literal: true
# Offline stub for topology/UV failures. Native save-and-reopen is checked separately.
require_relative '../jijeokdo/site3d/facade'

class Numeric
  def m = self
  def to_m = self
end
module Geom
  Point3d = Struct.new(:x,:y,:z) do
    def transform(_tr) = self
  end
end
module Sketchup
  Vertex = Struct.new(:position)
  Texture = Struct.new(:image_width,:image_height,:image_rep)
  Data = Struct.new(:data)
  class Face
    attr_reader :vertices, :material, :mapping, :normal
    def initialize(pts,normal)
      @vertices = pts.map { |p| Vertex.new(Geom::Point3d.new(*p)) }
      @normal = normal
      @attributes = {}
    end
    def get_attribute(ns,k) = @attributes[[ns,k]]
    def set_attribute(ns,k,val) = @attributes[[ns,k]]=val
    def position_material(mat,pairs,front)
      raise unless front
      @material = mat
      @mapping = Hash[*pairs]
    end
    def get_UVHelper(*) = self
    def get_front_UVQ(p)
      @mapping.fetch(p) { Geom::Point3d.new(1,1,1) }
    end
  end
  class Group
    attr_accessor :entities
    def transformation = self
    def inverse = self
    def get_attribute(ns,k) = ns=='siteplan' && k=='id' ? 'one' : nil
    def layer = self
    def visible? = true
  end
  class Materials < Hash
    def add(name) = self[name]=Material.new
  end
  class Material
    attr_reader :texture
    def texture=(path)
      @texture = Texture.new(1,1,Data.new(File.binread(path)))
    end
  end
end

def fails(message)
  yield
rescue RuntimeError => e
  raise e unless e.message.include?(message)
else
  raise 'Invalid photo or placement accepted'
end
png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
digest = Digest::SHA256.hexdigest(Base64.strict_decode64(png))
row = {'buildingId'=>'one','size'=>[1,1],'sha256'=>digest, 'credit'=>'test'}
wall = row.merge('plane'=>[[0,0,0],[4,0,0],[0,0,9]],'edge'=>0)
roof = row.merge('plane'=>[[0,0,9],[4,0,9],[0,4,9]],'roof'=>true)
data = {'scene_mode'=>'projection','facades'=>{'version'=>1,'items'=>[wall,roof],'images'=>{digest=>png}}}
materials = Sketchup::Materials.new
model = Struct.new(:materials).new(materials)
group = Sketchup::Group.new
face = Sketchup::Face.new([[4,0,0],[4,0,9],[0,0,9],[0,0,0]],[0,-1,0])
top = Sketchup::Face.new([[0,0,9],[4,0,9],[4,4,9],[0,4,9]],[0,0,1])
group.entities = [face,top]
Dir.mktmpdir do |folder|
  SitePlanFacade.generate(model,data,[group],folder)
  raise unless Dir.children(folder).empty?
end
record = SitePlanFacade.verify(model,data,[group])
raise unless record[:applied]==2 && record[:images]==1 && record[:roofs]==1 && record[:uvErrorPx].zero?
raise unless materials.size == 1 && face.material.equal?(top.material)
raise unless SitePlanFacade.verify(model,data.merge('scene_mode'=>'geometry'),[group])[:applied].zero?
face.mapping.values.first.x = 0.75
fails('오차') { SitePlanFacade.verify(model,data,[group]) }
fails('면과 사진') { SitePlanFacade.resolve(group,wall.merge('plane'=>[[0,1,0],[4,1,0],[0,1,9]])) }
fails('지문') { SitePlanFacade.image_data(png,'a'*64,[1,1],65536) }
fails('누락') { SitePlanFacade.verify(model,data,[]) }
puts 'facade mapping and rejection checks passed'
