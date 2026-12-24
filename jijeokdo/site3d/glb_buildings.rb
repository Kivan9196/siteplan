# frozen_string_literal: true

require 'base64'
require 'digest'
require 'json'
require 'zlib'

# Display GLB shells separately so every source SketchUp solid remains editable.
module SitePlanGlbBuildings
  extend self

  DETAIL = '29_건물상세_GLB'
  VWORLD_DETAIL = '29_건물상세_브이월드'
  ORIGINAL = '30_건물원본_솔리드'
  VERIFY_ERROR = '주변 건물 상세 검증 실패'
  DICT = 'siteplan.glb'
  PALETTE_STEP = 32
  MAX_POINTS = 200_000
  MAX_FACES = 200_000
  COLOR_VERTEX_TOLERANCE_M = 0.00005
  MAX_COLOR_RECHECK = 64

  def install_menu(model, menu)
    detail = model.layers[VWORLD_DETAIL] || model.layers[DETAIL]
    original = model.layers[ORIGINAL]
    return unless detail && original

    menu.add_item('주변 건물 상세 ↔ 원본') do
      next unless model.valid? && Sketchup.active_model == model && detail.valid? && original.valid?

      if detail.visible? && original.visible?
        original.visible = false
      elsif detail.visible?
        detail.visible = false
        original.visible = true
      elsif original.visible?
        original.visible = false
        detail.visible = true
      end
      model.active_view.invalidate
    end
  end

  def generate(model, payload, originals: nil, rows: nil)
    items = candidate_items(payload)
    return if items.empty?

    root = model.entities.add_group
    tag = payload['sourceType'] == 'vworld' ? VWORLD_DETAIL : DETAIL
    root.name = tag
    root.layer = model.layers.add(tag)
    root.layer.visible = true
    root.set_attribute(DICT, 'sha256', payload['sha256']) if payload['sha256']
    root.set_attribute(DICT, 'credit', payload['credit']) if payload['credit']
    palette = {}
    outcomes = items.map do |item|
      index = item['index']
      original = originals && originals[index]
      row = rows && rows[index]
      name = original ? original.name : "GLB #{item['source']}"
      detail = nil
      previous_layer = nil
      begin
        original.set_attribute(DICT, 'index', index) if original && row && original.get_attribute('siteplan', 'id') == row['id']
        check_original(original, row, item) if originals
        detail = root.entities.add_group
        detail.set_attribute('siteplan','confidence','derived')
        detail.name = name
        faces = populate(detail, item, model, palette)
        detail.set_attribute(DICT, 'index', index)
        detail.set_attribute(DICT, 'source', item['source'])
        detail.set_attribute('siteplan', 'id', row['id']) if row && row['id']
        if original
          previous_layer = original.layer
          original.layer = model.layers.add(ORIGINAL)
          original.layer.visible = false
        end
        { 'index' => index, 'faces' => faces }
      rescue StandardError => error
        detail.erase! if detail&.valid?
        original.layer = previous_layer if previous_layer
        { 'index' => index, 'reason' => error.message }
      end
    end
    root.set_attribute(DICT, 'outcomes', JSON.generate(outcomes))
    root
  rescue StandardError => error
    raise "#{VERIFY_ERROR} · #{error.message}"
  end

  def verify(model, payload, originals: nil, rows: nil)
    items = candidate_items(payload)
    return if items.empty?

    tag = payload['sourceType'] == 'vworld' ? VWORLD_DETAIL : DETAIL
    roots = model.entities.grep(Sketchup::Group).select { |group| group.name == tag }
    check(roots.length == 1, '상세 그룹 수')
    root = roots.first
    check(root.layer.name == tag && root.layer.visible? && !root.hidden?, '상세 표시 태그')
    check(root.get_attribute(DICT, 'credit') == payload['credit'], '상세 자료 출처') if payload['credit']
    check(root.get_attribute(DICT, 'sha256') == payload['sha256'], '상세 원본 지문')
    outcomes = JSON.parse(root.get_attribute(DICT, 'outcomes')).to_h { |row| [row['index'], row] }
    details = root.entities.grep(Sketchup::Group).group_by { |group| group.get_attribute(DICT, 'index') }
    hidden = originals && originals.select { |group| group.layer.name == ORIGINAL }
    original_by_index = originals && originals.group_by { |group| group.get_attribute(DICT, 'index') }
    check(outcomes.keys.sort == items.map { |item| item['index'] }.sort, '적용 대상 기록')
    check(details.keys.sort == outcomes.values.filter_map { |item| item['index'] if item['faces'] }.sort, '유효 상세 건물 수')
    check(!hidden || hidden.length == details.length, '숨긴 원본·상세 그룹 수')

    entries = items.map do |item|
      index = item['index']
      row = rows && rows[index]
      outcome = outcomes.fetch(index)
      detail = details.fetch(index, [])
      original = original_by_index && original_by_index.fetch(index, [])
      result = { 'id' => row && row['id'], 'index' => index, 'source' => item['source'], 'applied' => outcome.key?('faces') }
      if result['applied']
        check(detail.length == 1, "#{index} 상세 중복")
        group = detail.first
        check(group.get_attribute(DICT, 'source') == item['source'] && group.get_attribute('siteplan', 'id') == result['id'], "#{index} 상세 원본 ID")
        check(!group.hidden? && group.layer.visible?, "#{index} 상세 표시")
        faces = group.entities.grep(Sketchup::Face)
        check(faces.size.positive? && faces.size == outcome['faces'], "#{index} 실제 상세 면 수")
        if original
          check(original.length == 1 && original.first.layer.name == ORIGINAL && !original.first.layer.visible?, "#{index} 원본 솔리드 숨김")
          check_original(original.first, row, item)
        end
        result.merge!('faces' => faces.size, 'bounds' => bounds(group), 'sha256' => geometry_digest(faces),
                      'sourceSolid' => !!original, 'sourceHeight' => row && row['height'], 'sourceHidden' => !!original)
      else
        check(detail.empty?, "#{index} 보류 상세 잔류")
        if original
          check(original.length == 1 && original.first.layer.name != ORIGINAL && original.first.layer.visible? && !original.first.hidden?, "#{index} 보류 원본 표시")
          check_source(original.first, row)
        end
        result.merge!('faces' => 0, 'reason' => outcome.fetch('reason'), 'sourceSolid' => !!original,
                      'sourceHeight' => row && row['height'], 'sourceHidden' => false)
      end
      result
    end
    applied = entries.count { |entry| entry['applied'] }
    { 'version' => 1, 'requested' => entries.length, 'applied' => applied, 'fallback' => entries.length - applied,
      'faces' => entries.sum { |entry| entry['faces'] }, 'entries' => entries }
  rescue StandardError => error
    raise "#{VERIFY_ERROR} · #{error.message}"
  end

  private

  def check(condition, message)
    raise message unless condition
  end

  def candidate_items(payload)
    return [] unless payload

    check(payload['version'] == 1 && payload['items'].is_a?(Array), '입력 형식')
    items = payload['items']
    check(items.all? { |item| item.is_a?(Hash) && item['index'].is_a?(Integer) && item['index'] >= 0 && item['source'].is_a?(Integer) }, '입력 인덱스 또는 GLB 객체')
    check(items.map { |item| item['index'] }.uniq.size == items.size, '중복 입력 인덱스')
    items
  end

  def check_original(original, row, item)
    check_source(original, row)
    check(!row['target'] && !original.get_attribute('siteplan', 'target'), '사업 대상지 원본 유지')
    check(!item['id'] || item['id'] == row['id'], '원본 건물 ID 불일치')
  end

  def check_source(original, row)
    check(original && row && original.get_attribute('siteplan', 'id') == row['id'], '원본 건물 ID 불일치')
    check(original.manifold? && (original.bounds.depth.to_m - row['height']).abs < 0.001, '원본 솔리드 또는 높이 불일치')
  end

  def decode(item)
    points = item['vertices']
    faces = item['triangles']
    check(points.is_a?(Integer) && points.between?(3, MAX_POINTS) && faces.is_a?(Integer) && faces.between?(1, MAX_FACES), '건물 면 자료 크기')
    raw = inflate(item['mesh'], (points + faces) * 12)
    xyz = raw.byteslice(0, points * 12).unpack('e*')
    indices = raw.byteslice(points * 12, faces * 12).unpack('L<*')
    check(xyz.all?(&:finite?) && indices.all? { |index| index < points }, '건물 좌표 또는 삼각 인덱스')
    [xyz, indices]
  end

  def inflate(encoded, expected)
    check(encoded.is_a?(String) && encoded.bytesize <= (expected * 2 + 64), '건물 압축 자료 크기')
    compressed = Base64.strict_decode64(encoded)
    raw = ''.b
    inflater = Zlib::Inflate.new
    inflater.inflate(compressed) do |chunk|
      check(raw.bytesize + chunk.bytesize <= expected, '건물 압축 해제 크기')
      raw << chunk
    end
    check(inflater.finished? && inflater.total_in == compressed.bytesize && raw.bytesize == expected, '건물 압축 구조')
    raw
  ensure
    inflater&.close
  end

  def populate(group, item, model, palette)
    xyz, indices = decode(item)
    mesh = Geom::PolygonMesh.new(item['vertices'], item['triangles'])
    slots = xyz.each_slice(3).map { |p| mesh.add_point(Geom::Point3d.new(*p.map(&:m))) }
    indices.each_slice(3) do |indices3|
      polygon = indices3.map { |index| slots.fetch(index) }
      check(polygon.uniq.length == 3, '병합 후 퇴화 삼각형')
      mesh.add_polygon(*polygon)
    end
    material = palette_material(item['rgb'], model, palette)
    check(group.entities.fill_from_mesh(mesh, true, Geom::PolygonMesh::NO_SMOOTH_OR_HIDE, material, material), '건물 상세 메쉬 생성')
    faces = group.entities.grep(Sketchup::Face)
    count = faces.size
    check(count == item['triangles'], "입력 #{item['triangles']}면, 생성 #{count}면")
    color_faces(faces, xyz, indices, mesh, slots, item, model, palette) if item.key?('palette') || item.key?('faceColors')
    # Hide only shared coplanar triangles. Creases, outlines and openings remain visible.
    group.entities.grep(Sketchup::Edge).each do |edge|
      a,b,*others = edge.faces
      edge.hidden = true if a && b && others.empty? && a.normal.dot(b.normal) >= 1.0 - 1e-8
    end
    count
  end

  def color_faces(faces, xyz, indices, mesh, slots, item, model, palette)
    colors = item['palette']
    check(colors.is_a?(Array) && colors.size.between?(1, 32), '건물 면색 팔레트')
    materials = colors.map { |color| palette_material(color, model, palette) }
    color_slots = inflate(item['faceColors'], faces.length)
    coordinates = xyz.each_slice(3).map { |point| point.map { |value| coordinate_key(value) } }
    expected = {}
    indices.each_slice(3).with_index do |triangle, index|
      palette_index = color_slots.getbyte(index)
      key = triangle.map { |i| coordinates[i] }.sort
      check(palette_index < materials.length && !expected.key?(key), '건물 면색 인덱스 또는 형상 중복')
      expected[key] = [materials[palette_index], triangle]
    end
    unmatched = []
    faces.each do |face|
      entry = expected.delete(face_key(face))
      if entry
        face.material = face.back_material = entry.first
      else
        unmatched << face
      end
    end
    recheck_colors(unmatched, expected.values, mesh, slots) unless unmatched.empty?
  end

  def recheck_colors(unmatched, remaining, mesh, slots)
    error = '건물 면색과 실제 삼각형 지문 불일치'
    check(unmatched.size == remaining.size && unmatched.size <= MAX_COLOR_RECHECK, error)
    points = remaining.map do |_, triangle|
      triangle.map { |index| mesh.point_at(slots[index]).to_a.map(&:to_m) }
    end
    matched = unmatched.map do |face|
      actual = face.vertices.map { |vertex| vertex.position.to_a.map(&:to_m) }
      candidates = points.each_index.select { |index| triangle_matches?(actual, points[index]) }
      check(candidates.size == 1, error)
      candidates.first
    end
    check(matched.uniq.size == matched.size, error)
    unmatched.zip(matched).each do |face, index|
      face.material = face.back_material = remaining[index].first
    end
  end

  def triangle_matches?(actual, expected)
    limit = COLOR_VERTEX_TOLERANCE_M**2
    expected.permutation.any? do |triangle|
      actual.zip(triangle).all? { |point, source| point.zip(source).sum { |a, b| (a - b)**2 } <= limit }
    end
  end

  def palette_material(rgb, model, palette)
    check(rgb.is_a?(Array) && rgb.length == 3 && rgb.all? { |byte| byte.is_a?(Integer) && byte.between?(0, 255) }, '건물 대표색')
    key = rgb.map { |byte| [((byte + PALETTE_STEP / 2) / PALETTE_STEP) * PALETTE_STEP, 255].min }
    palette[key] ||= begin
      material = model.materials.add(format('siteplan_GLB_%02X%02X%02X', *key))
      material.color = Sketchup::Color.new(*key)
      material
    end
  end

  def bounds(group)
    box = group.bounds
    [box.min, box.max].flat_map { |point| point.to_a.map { |value| value.to_m.round(4) } }
  end

  def geometry_digest(faces)
    signatures = faces.map { |face| [face.material&.name, face_key(face)] }
    Digest::SHA256.hexdigest(JSON.generate(signatures.sort_by { |material, vertices| [material.to_s, vertices] }))
  end

  def face_key(face)
    face.vertices.map { |vertex| vertex.position.to_a.map { |value| coordinate_key(value.to_m) } }.sort
  end

  def coordinate_key(meters)
    scaled = meters * 10_000
    # Remove the rounding noise of SketchUp's metre/inch round-trip at exact ties.
    (scaled.negative? ? scaled - 1e-8 : scaled + 1e-8).round
  end

  public :populate, :geometry_digest, :bounds
end
