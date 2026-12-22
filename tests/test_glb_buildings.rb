# frozen_string_literal: true

require_relative '../jijeokdo/site3d/glb_buildings'

class Numeric
  def m = self
  def to_m = self
end

module Geom
  Point3d = Struct.new(:x, :y, :z)

  class PolygonMesh
    NO_SMOOTH_OR_HIDE = 0
    attr_reader :points, :polygons

    def initialize(_points, _faces)
      @points = []
      @polygons = []
    end

    def add_point(point)
      @points << point unless @points.include?(point)
      @points.index(point) + 1
    end

    def add_polygon(*indices)
      @polygons << indices.map { |index| @points.fetch(index - 1) }
    end

    def point_at(index) = @points.fetch(index - 1)
  end
end

module Sketchup
  class << self
    attr_accessor :active_model
  end

  Color = Struct.new(:r, :g, :b)
  Vec = Struct.new(:x, :y, :z) do
    def dot(other) = x * other.x + y * other.y + z * other.z
  end
  Face = Struct.new(:vertices, :material, :normal, :back_material)
  Edge = Struct.new(:faces, :hidden)
  Vertex = Struct.new(:position)
  Bounds = Struct.new(:min, :max, :depth)
  Material = Struct.new(:name, :color)

  class Tag
    attr_reader :name
    attr_accessor :visible
    def initialize(name)
      @name = name
      @visible = true
    end
    def visible? = @visible
    def valid? = true
  end

  class Entities < Array
    def add_group
      Group.new.tap { |group| self << group }
    end

    def fill_from_mesh(mesh, _weld, _flags, material, _back)
      edges = Hash.new { |dict, key| dict[key] = [] }
      mesh.polygons.each do |points|
        normal = points.any? { |point| point.z != 0 } ? Vec.new(1, 0, 0) : Vec.new(0, 0, 1)
        face = Face.new(points.map { |point| Vertex.new(point) }, material, normal)
        self << face
        (points + [points.first]).each_cons(2) { |p, q| edges[[p.to_a, q.to_a].sort] << face }
      end
      edges.each_value { |faces| self << Edge.new(faces, false) }
      true
    end
  end

  class Group
    attr_accessor :name, :layer
    attr_reader :entities

    def initialize
      @entities = Entities.new
      @layer = Tag.new('Untagged')
      @attributes = {}
    end

    def bounds = Bounds.new(Geom::Point3d.new(0, 0, 0), Geom::Point3d.new(1, 1, 1), 1)
    def hidden? = false
    def valid? = !@erased
    def erase! = @erased = true
    def manifold? = true
    def set_attribute(dict, name, value) = @attributes[[dict, name]] = value
    def get_attribute(dict, name) = @attributes[[dict, name]]
    def delete_attribute(dict, name) = @attributes.delete([dict, name])
  end

  class Entities
    def grep(klass) = super.select { |record| !record.is_a?(Group) || record.valid? }
  end

  class Tags < Hash
    def add(name) = self[name] ||= Tag.new(name)
  end

  class Materials < Hash
    def add(name) = self[name] ||= Material.new(name)
  end

  class View
    def invalidate; end
  end

  class Model
    attr_reader :entities, :layers, :materials, :active_view
    def initialize
      @entities = Entities.new
      @layers = Tags.new
      @materials = Materials.new
      @active_view = View.new
    end
    def valid? = true
  end
end

class Menu
  def add_item(_text, &click) = @click = click
  def click = @click.call
  def available? = !!@click
end

def check(condition, message)
  raise message unless condition
end

def payload_item(index, id, triangles)
  points = [0,0,0, 1,0,0, 1,1,0, 0,1,0, 0,1,1]
  raw = points.pack('e*') + triangles.flatten.pack('L<*')
  { 'index' => index, 'source' => 100 + index, 'id' => id, 'vertices' => 5, 'triangles' => triangles.size,
    'rgb' => [121,120,254], 'mesh' => Base64.strict_encode64(Zlib::Deflate.deflate(raw)) }
end

model = Sketchup::Model.new
Sketchup.active_model = model
menu = Menu.new
SitePlanGlbBuildings.install_menu(model, menu)
check(!menu.available?, 'Empty model received a detail menu')

rows = %w[a b c].map { |id| { 'id' => id, 'height' => 1, 'target' => id == 'c' } }
originals = rows.map do |row|
  Sketchup::Group.new.tap { |group| row.each { |key, value| group.set_attribute('siteplan', key, value) } }
end
triangles = [[0,1,2],[0,2,3],[2,3,4]]
good = payload_item(0, 'a', triangles)
bad = payload_item(1, 'b', [[1,1,2]])
target = payload_item(2, 'c', triangles)
payload = { 'version' => 1, 'items' => [good,bad,target] }
root = SitePlanGlbBuildings.generate(model, payload, originals: originals, rows: rows)
proof = SitePlanGlbBuildings.verify(model, payload, originals: originals, rows: rows)
check(proof.values_at('requested','applied','fallback','faces') == [3,1,2,3], 'Detail or fallback counts differ')
check(proof['entries'].all? { |entry| entry['sourceSolid'] && entry['sourceHeight'] == 1 }, 'Source solid is missing from the proof')
check(!originals.first.layer.visible? && originals.drop(1).all? { |group| group.layer.visible? }, 'Incorrect source visibility')
edges = root.entities.grep(Sketchup::Group).first.entities.grep(Sketchup::Edge)
check(edges.count(&:hidden) == 1, 'Detail hides a crease or fails to hide a coplanar edge')
check(model.materials.size == 1, 'Repeated colors are not shared')
SitePlanGlbBuildings.install_menu(model, menu)
menu.click
check(!root.layer.visible? && originals.first.layer.visible?, 'Could not return to original display')
menu.click
check(root.layer.visible? && !originals.first.layer.visible?, 'Could not return to detail display')
root.layer.visible = false
menu.click
check(!root.layer.visible? && !originals.first.layer.visible?, 'Disabled layers should remain disabled')
root.layer.visible = true
detail = root.entities.grep(Sketchup::Group).first
detail.entities.delete(detail.entities.grep(Sketchup::Face).first)
begin
  SitePlanGlbBuildings.verify(model, payload, originals: originals, rows: rows)
  raise 'Missing face passed verification'
rescue RuntimeError => error
  raise unless error.message.start_with?(SitePlanGlbBuildings::VERIFY_ERROR)
end

standalone = Sketchup::Model.new
SitePlanGlbBuildings.generate(standalone, payload.merge('items' => [good]))
check(SitePlanGlbBuildings.verify(standalone, payload.merge('items' => [good]))['applied'] == 1, 'Standalone mesh failed')

colored = good.merge('palette' => [[50,60,60],[220,200,150]],
                     'faceColors' => Base64.strict_encode64(Zlib::Deflate.deflate([1,1,0].pack('C*'))))
colored_model = Sketchup::Model.new
colored_payload = payload.merge('items' => [colored])
colored_root = SitePlanGlbBuildings.generate(colored_model, colored_payload)
colored_faces = colored_root.entities.grep(Sketchup::Group).first.entities.grep(Sketchup::Face)
check(colored_faces.map { |face| face.material.name }.uniq.size == 2, 'The roof and wall colors were not kept')
check(colored_faces.all? { |face| face.material == face.back_material }, 'Back face lost its material')
check(SitePlanGlbBuildings.verify(colored_model, colored_payload)['applied'] == 1, 'Colored mesh failed verification')
check(SitePlanGlbBuildings.send(:coordinate_key, -434.71874999999994) == -4_347_188,
      'Metre conversion split an exact half-step coordinate')

model_mesh = Geom::PolygonMesh.new(3, 1)
triangle = [[0.000049,0,0], [1,0,0], [0,1,0]].map { |q| Geom::Point3d.new(*q) }
slots = triangle.map { |point| model_mesh.add_point(point) }
visible = [Geom::Point3d.new(0.000052,0,0), triangle[1], triangle[2]].map { |point| Sketchup::Vertex.new(point) }
repair = Sketchup::Face.new(visible.reverse)
material = Sketchup::Material.new('nearby')
SitePlanGlbBuildings.send(:recheck_colors, [repair], [[material,[0,1,2]]], model_mesh, slots)
check(repair.material == material && repair.back_material == material, 'Unambiguous nearby vertices lost the original face color')
repaired_item = { 'palette' => [[50,60,60]], 'faceColors' => Base64.strict_encode64(Zlib::Deflate.deflate([0].pack('C*'))) }
SitePlanGlbBuildings.send(:color_faces, [repair], triangle.flat_map(&:to_a), [0,1,2], model_mesh, slots, repaired_item, colored_model, {})
check(repair.material.color == Sketchup::Color.new(64,64,64), 'Color correspondence did not use the mesh point slots')
begin
  duplicate = Sketchup::Face.new(visible)
  SitePlanGlbBuildings.send(:recheck_colors, [repair,duplicate], [[material,[0,1,2]],[material,[0,1,2]]], model_mesh, slots)
  raise 'Ambiguous near matches passed verification'
rescue RuntimeError => error
  raise unless error.message.include?('지문 불일치')
end
puts 'GLB building appearance, fallback, and verification passed'
