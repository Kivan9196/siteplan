# frozen_string_literal: true

# Run with Ruby, outside SketchUp. A single terrain triangle isolates the
# renderer contract; actual solid topology is checked in the native exporter.
require 'json'
require 'tempfile'
require_relative '../jijeokdo/site3d/bodies'
require_relative '../jijeokdo/site3d/grading'

class Numeric
  def m = self
  def to_m = self
end

module Geom
  Point3d = Struct.new(:x,:y,:z) do
    def transform(_tr) = self
    def -(other) = self.class.new(x-other.x,y-other.y,z-other.z)
    def cross(other) = self.class.new(0,0,x*other.y-y*other.x)
    def dot(other) = z*other.z
  end
end

module Sketchup
  Color = Struct.new(:r,:g,:b)
  Layer = Struct.new(:name,:visible?)
  Vertex = Struct.new(:position)
  Edge = Struct.new(:faces)
  Texture = Struct.new(:image_width,:image_height,:image_rep)
  Image = Struct.new(:data)
  class Material
    attr_accessor :color
    attr_reader :texture
    def texture=(path)
      raise 'Missing texture' unless File.file?(path)
      @texture = Texture.new(4096,2048,Image.new('embedded'))
    end
  end
  class Materials < Hash
    def add(name) = self[name] = Material.new
  end
  class Entity
    def attributes = @attributes ||= {}
    def get_attribute(ns,key,fallback=nil) = attributes.fetch([ns,key],fallback)
    def set_attribute(ns,key,value) = attributes[[ns,key]] = value
  end
  class Face < Entity
    attr_reader :vertices, :material, :pairs
    def initialize(points)
      @vertices = points.map { |p| Vertex.new(p) }
    end
    def normal = Geom::Point3d.new(0,0,1)
    def area(_tr) = 0.5 / 0.0254**2
    def position_material(mat,pairs,_front)
      @material = mat
      @pairs = Hash[*pairs]
    end
    def get_UVHelper(*)
      raise 'Untextured terrain queried UVs' unless @material
      self
    end
    def get_front_UVQ(pos) = @pairs.fetch(pos)
  end
  class Entities < Array
    def add_group = Group.new.tap { |g| self << g }
    def add_face(pts) = Face.new(pts).tap { |f| self << f }
  end
  class Group < Entity
    attr_accessor :name,:material,:layer,:hidden
    def visible? = !hidden
    def manifold? = true
    def transformation = nil
    def entities = @entities ||= Entities.new
    def materials = @materials ||= Materials.new
    def active_view = self
    def invalidate = nil
  end
end

def rejects(fragment)
  yield
rescue RuntimeError => e
  raise unless e.message.include?(fragment)
else
  raise "Expected failure: #{fragment}"
end

def triangle(mode)
  model = Sketchup::Group.new
  root = model.entities.add_group
  root.name = '01_녹지'
  root.layer = Sketchup::Layer.new(root.name,true)
  nodes = [[0,0,0,0,1],[1,0,0,1,1],[0,1,0,0,0]]
  data = {'scene_mode'=>mode,'triangles'=>[[0,1,2]],'nodes'=>nodes}
  body = {name:'park', layer:root.name, color:'90AF84', confidence:'record', ids:[0], n:1,
          area:0.5, f:[[0,1,2]], p:nodes, depth:0.2, support:'ground'}
  Tempfile.create('scene') do |file|
    file.write(JSON.generate(body))
    file.close
    data['scene'] = {'groundSHA256'=>Digest::SHA256.file(file.path).hexdigest,'textureSize'=>[4096,2048]} if mode == 'projection'
    mat = SitePlanBodies.ground_material(model,data,mode == 'geometry' ? nil : file.path)
    SitePlanBodies.generate(model,data,file.path,mat)
  end
  [model,data,root,root.entities.first]
end

model,data,root,part = triangle('geometry')
report,err,mat = SitePlanBodies.verify(model,data)
raise unless report[:terrainTexture] == {width:0,height:0,faces:0} && err.zero? && !mat
raise unless part.material.color.to_a == [144,175,132] && part.entities.first.get_attribute('siteplan','tin') == 0
SitePlanGrade.show(model,true)
raise unless root.visible? && root.layer.visible?
part.hidden = true
rejects('표시 오류') { SitePlanBodies.verify(model,data) }
part.hidden = false
part.material.color.r = 3
rejects('재질') { SitePlanBodies.verify(model,data) }

model,data,_,part = triangle('projection')
report,err,mat = SitePlanBodies.verify(model,data)
raise unless report[:terrainTexture] == {width:4096,height:2048,faces:1} && err.zero?
face = part.entities.first
raise unless face.pairs.values.map(&:to_a) == [[0,0,1],[1,0,1],[0,1,1]]
face.pairs.values.first.x += 1.0/4096
raise unless SitePlanBodies.verify(model,data)[1] == 1.0
rejects('해상도') { SitePlanBodies.verify(model,data.merge('scene'=>data['scene'].merge('textureSize'=>[256,256]))) }
mat.texture.image_rep.data = ''
rejects('복원 오류') { SitePlanBodies.verify(model,data) }
rejects('원본이 변경') { SitePlanBodies.ground_material(model,data,__FILE__) }

model,data = triangle('legacy')
data.delete('scene_mode')
raise unless SitePlanBodies.verify(model,data).last == model.materials['필지도로_자체지도']
SitePlanBodies.check_projected_streets({},'22'=>0,'23'=>0)
SitePlanBodies.check_projected_streets({'22_보도'=>2},'22'=>14,'23'=>0)
rejects('시설 수') { SitePlanBodies.check_projected_streets({'23_노면표시'=>1},'22'=>0,'23'=>0) }
puts 'SketchUp ground modes, projection UV, material and layer checks passed'
