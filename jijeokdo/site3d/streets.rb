# frozen_string_literal: true
# Sidewalks, road paint and street furniture from data['streets'] (see streets.py).
# Elements the user left out arrive empty; their tag group is not created.
require_relative 'forest'
module JijeokStreets
  extend self
  WALK = '#C9C3B6'
  PAINT = { 'yellow' => '#E3B23C', 'white' => '#F1F1EC', 'blue' => '#3C6FB4' }
  POLE = '#5D6266'
  LAMP = '#E8E6DC'
  LEAVES = %w[#5F8A5A #6E9663 #557E57].freeze
  CHUNK = 20_000
  TAGS = { '27' => '27_지하차도 진입부 추정', '22' => '22_보도 (폭원 규칙·정밀도로)', '23' => '23_노면표시', '24' => '24_교통시설 (정밀도로)',
           '25' => '25_가로등 (규칙 배치)', '26' => '26_가로수 (규칙 배치)' }.freeze

  def pt(p)
    Geom::Point3d.new(p[0].m, p[1].m, p[2].m)
  end

  def tag(model, name)
    g = model.entities.add_group
    g.name = name
    g.layer = model.layers.add(name)
    g
  end

  # Axis-aligned box [x0,y0,z0]-[x1,y1,z1] (m) as its own group so it never merges with the pole.
  def box(ents, a, b, color)
    g = ents.add_group
    f = g.entities.add_face([a[0].m, a[1].m, a[2].m], [b[0].m, a[1].m, a[2].m], [b[0].m, b[1].m, a[2].m], [a[0].m, b[1].m, a[2].m])
    f.reverse! if f.normal.z < 0
    f.pushpull((b[2] - a[2]).m)
    g.material = color
    g
  end

  # Pole at the origin, arm along +x over the road, lamp head at its end.
  def light_definition(model, height)
    name = format('JIJEOK 가로등 %gm', height)
    found = model.definitions[name]
    return found if found
    d = model.definitions.add(name)
    pole = d.entities.add_group
    base = pole.entities.add_face(pole.entities.add_circle(ORIGIN, Z_AXIS, 0.09.m, 8))
    base.reverse! if base.normal.z < 0
    base.pushpull(height.m)
    pole.material = POLE
    box(d.entities, [0.0, -0.04, height - 0.32], [1.8, 0.04, height - 0.24], POLE)
    box(d.entities, [1.2, -0.15, height - 0.42], [1.95, 0.15, height - 0.30], LAMP)
    d
  end

  def tree_definition(model, diameter = nil)
    name = 'JIJEOK 가로수'
    name += " 수관 #{diameter}" if diameter
    found = model.definitions[name]
    return found if found
    d = model.definitions.add(name)
    trunk = d.entities.add_group
    base = trunk.entities.add_face(trunk.entities.add_circle(ORIGIN, Z_AXIS, (0.12 * 3.4 / (diameter || 3.4)).m, 6))
    base.reverse! if base.normal.z < 0
    base.pushpull(2.6.m)
    trunk.material = '#77644E'
    crown = d.entities.add_group
    ring = 8.times.map { |i| [Math.cos(i * Math::PI / 4) * 1.7.m, Math.sin(i * Math::PI / 4) * 1.7.m, 4.3.m] }
    ring.each_with_index do |p, i|
      q = ring[(i + 1) % 8]
      crown.entities.add_face(p, q, [0, 0, 6.9.m])
      crown.entities.add_face(q, p, [0, 0, 2.5.m])
    end
    d
  end

  def generate(model, data, plan={})
    s = data['streets']
    return {} unless s
    out = {}
    labels = TAGS.dup
    registered_trees = s.fetch('registered_trees', [])
    registered_lights = s.fetch('registered_lights', []).to_h { |row| [row['index'],row] }
    labels['25'] = '25_가로등 (등록 위치 포함)' unless registered_lights.empty?
    labels['26'] = '26_가로수 (등록 위치·수종 포함)' unless registered_trees.empty?
    group = Hash.new { |h, k| h[k] = tag(model, labels[k]) }
    ground = 'ground' if data['supports']
    f = s['furniture']
    lights = f.fetch('lights', [])
    unless lights.empty?
      ents = group['25'].entities
      distant = SitePlanCost.indices(plan,'lights')
      lights.each_with_index do |(x, y, z, angle, height),i|
        tr = Geom::Transformation.translation(pt([x, y, z])) * Geom::Transformation.rotation(ORIGIN, Z_AXIS, angle.degrees)
        low = distant.include?(i)
        instance = ents.add_instance(low ? SitePlanCost.light(model,height) : light_definition(model,height), tr)
        if (row = registered_lights[i])
          instance.name = "가로등 · #{row['id']}"
          instance.layer = model.layers.add('25_가로등 등록 위치')
          row.each { |k,v| instance.set_attribute('siteplan',k,v) }
        end
        instance.set_attribute('siteplan','confidence',row ? 'record' : 'estimate')
        instance.set_attribute('siteplan', 'supportId', ground) if ground
        SitePlanCost.stamp(instance,i,low)
      end
      out['lights'] = lights.size
    end
    trees = f.fetch('trees', [])
    unless trees.empty?
      ents = group['26'].entities
      lod = SitePlanForest.plan(data)
      distant = SitePlanCost.indices(plan,'street_trees')
      trees.each_with_index do |(x, y, z), i|
        row = registered_trees[i]
        diameter = row && row['crownM']
        scale = if diameter
                  Geom::Transformation.scaling(ORIGIN, diameter/3.4, diameter/3.4, row.fetch('heightM')/6.9)
                else
                  Geom::Transformation.scaling(ORIGIN, 0.85 + 0.05 * (i % 5))
                end
        tr = Geom::Transformation.translation(pt([x, y, z])) *
             Geom::Transformation.rotation(ORIGIN, Z_AXIS, (i * 47 % 360).degrees) * scale
        low = distant.include?(i)
        item = lod && lod['trees']['street_trees'].fetch(i)
        shape = if low
                  SitePlanCost.tree(model,diameter:diameter)
                elsif item
                  SitePlanForest.definition(model,lod,item)
                else
                  tree_definition(model,diameter)
                end
        instance = ents.add_instance(shape,tr)
        instance.material = item ? '#'+item['color'] : LEAVES[i % LEAVES.size]
        SitePlanForest.stamp(instance,item) if item
        if row
          instance.name = "가로수 · #{row['species']}"
          instance.layer = model.layers.add(diameter ? '26_가로수 측정 치수' : '26_가로수 등록 위치·수종')
          row.each { |k,v| instance.set_attribute('siteplan',k,v) unless k == 'xyz' }
        elsif !registered_trees.empty?
          instance.layer = model.layers.add('26_가로수 규칙 배치')
        end
        instance.set_attribute('siteplan','confidence',row ? 'record' : 'estimate')
        instance.set_attribute('siteplan', 'supportId', ground) if ground
        SitePlanCost.stamp(instance,i,low)
      end
      out['trees'] = trees.size
    end
    out
  end

  def paint_signature(model)
    group = model.entities.grep(Sketchup::Group).find { |item| item.name == TAGS['23'] }
    return [] unless group
    buckets = Hash.new { |map, key| map[key] = [] }
    group.entities.grep(Sketchup::Group).each do |item|
      key = [item.name,item.layer.name,item.get_attribute('siteplan','supportId','').to_s,item.material&.color&.to_a]
      item.entities.grep(Sketchup::Face).each do |face|
        next if item.get_attribute('siteplan','body') && face.normal.z<=0
        rings = face.loops.map do |loop|
          points = loop.vertices.map do |vertex|
            vertex.position.transform(item.transformation).transform(group.transformation).to_a.map { |n| (n.to_m*1_000_000).round }
          end
          [loop.outer?,points.sort]
        end
        buckets[key] << [rings.sort_by { |outer,_| outer ? 0 : 1 },face.material&.color&.to_a,
                          face.back_material&.color&.to_a,face.casts_shadows?]
      end
    end
    buckets.sort_by { |key,_| key.to_json }.map do |key,parts|
      unique = parts.map(&:to_json).uniq.sort
      [key,unique.length,Digest::SHA256.hexdigest(unique.join("\n"))]
    end
  end

  # Faces in 22–24 (mesh groups), instances in 25–26.
  def faces(model)
    TAGS.keys.to_h do |code|
      roots = model.entities.grep(Sketchup::Group)
      if code=='24'
        next [code,roots.select { |x| x.name.start_with?('24_') }.sum { |root| root.entities.grep(Sketchup::Group).sum { |g| g.entities.grep(Sketchup::Face).size } }]
      end
      g = roots.find { |x| x.name.start_with?("#{code}_") }
      n = if g.nil? then 0
          elsif %w[25 26].include?(code) then g.entities.grep(Sketchup::ComponentInstance).size
          else g.entities.grep(Sketchup::Group).sum { |c| c.entities.grep(Sketchup::Face).size }
          end
      [code, n]
    end
  end
end
