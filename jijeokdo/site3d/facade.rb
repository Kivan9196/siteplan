# frozen_string_literal: true

require 'base64'
require 'digest'
require 'tmpdir'

# Project onto existing SketchUp solid faces. No cloned geometry, no web tiles.
module SitePlanFacade
  extend self
  DICT = 'siteplan.photo'
  LIMIT = 24 * 1024 * 1024
  EPS = 0.0001

  def entries(data)
    return [] unless data['scene_mode'] == 'projection' && data['facades']
    photos = data['facades']
    unless photos['version'] == 1 && photos['items'].is_a?(Array) && photos['items'].length.between?(1, 32)
      raise '건물 사진 설정 오류'
    end
    photos['items']
  end

  def image_data(encoded, digest, size, remaining)
    unless digest.is_a?(String) && digest.match?(/\A[0-9a-f]{64}\z/) &&
           encoded.is_a?(String) && encoded.bytesize <= ((remaining + 2) / 3) * 4
      raise '외벽사진 용량 또는 지문 오류'
    end
    raw = Base64.strict_decode64(encoded)
    unless raw.bytesize <= remaining && raw.start_with?("\x89PNG\r\n\x1a\n".b) &&
           raw.byteslice(16, 8).unpack('NN') == size && size.all? { |x| x.between?(1, 1536) } &&
           Digest::SHA256.hexdigest(raw) == digest
      raise '외벽사진 크기 또는 지문 불일치'
    end
    raw
  end

  def vector(a, b)
    3.times.map { |i| b[i] - a[i] }
  end

  def dot(a, b)
    a[0]*b[0] + a[1]*b[1] + a[2]*b[2]
  end

  def coords(p)
    [p.x.to_m, p.y.to_m, p.z.to_m]
  end

  def basis(row)
    a, x, y = row.fetch('plane')
    u = vector(a,x)
    v = vector(a,y)
    du = dot(u,u).to_f
    dv = dot(v,v).to_f
    raise '건물 사진 축 오류' unless du > 1e-8 && dv > 1e-8 && dot(u,v).abs < 1e-6
    n = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
    [a,u.map { |t| t/du },v.map { |t| t/dv },n.map { |t| t/Math.sqrt(du*dv) }]
  end

  def resolve(group, row)
    a, u, v, n = basis(row)
    faces = group.entities.grep(Sketchup::Face).filter_map do |face|
      next if dot(n,face.normal.to_a) < 0.99999
      samples = face.vertices.map do |vertex|
        p = vertex.position
        d = vector(a, coords(p.transform(group.transformation)))
        [p,dot(d,u),dot(d,v),dot(d,n)]
      end
      next unless samples.all? { |_,x,y,z| z.abs < EPS && x.between?(-EPS,1+EPS) && y.between?(-EPS,1+EPS) }
      spans = [1,2].map { |k| samples.map { |s| s[k] }.minmax }
      next unless spans.all? { |lo,hi| lo.abs < EPS && (hi-1).abs < EPS }
      [face,samples]
    end
    raise '외벽 또는 지붕 면과 사진의 좌표가 다릅니다' unless faces.length == 1
    faces.first
  end

  def targets(data, groups)
    ids = groups.group_by { |g| g.get_attribute('siteplan','id').to_s }
    entries(data).map do |row|
      members = ids[row.fetch('buildingId')]
      unless members&.length == 1 && !members.first.get_attribute('siteplan','target') &&
             !members.first.get_attribute('siteplan','clipped') && members.first.layer.visible?
        raise '사진 대상 건물 누락 또는 상세 건물 중복'
      end
      face, samples = resolve(members.first, row)
      [members.first, row, face, samples]
    end
  end

  def generate(model, data, groups, dir)
    return if entries(data).empty?
    materials = {}
    remaining = LIMIT
    Dir.mktmpdir('facade_',dir) do |folder|
      targets(data, groups).each_with_index do |(group, row, face, _), i|
        digest = row.fetch('sha256')
        materials[digest] ||= begin
          raw = image_data(data['facades']['images'].fetch(digest),digest,row['size'],remaining)
          remaining -= raw.bytesize
          filename = File.join(folder,digest+'.png')
          File.binwrite(filename,raw)
          mat = model.materials.add('건물사진_'+digest[0,16])
          mat.texture = filename
          mat
        end
        raise '사진 대상 중복' if face.get_attribute(DICT,'index')
        pairs = row.fetch('plane').zip([[0,0],[1,0],[0,1]]).flat_map do |xyz, uv|
          p = Geom::Point3d.new(*xyz.map(&:m)).transform(group.transformation.inverse)
          [p, Geom::Point3d.new(uv[0],uv[1],1)]
        end
        face.position_material(materials.fetch(digest),pairs,true)
        face.set_attribute(DICT,'index',i)
        face.set_attribute(DICT,'sha256',digest)
        face.set_attribute(DICT,'credit',row.fetch('credit',''))
      end
    end
  end

  def verify(model, data, groups)
    rows = entries(data)
    return {applied:0, images:0} if rows.empty?
    max_px = 0.0
    signatures = {}
    targets(data, groups).each_with_index do |(_, row, face, samples), i|
      digest = row.fetch('sha256')
      texture = face.material&.texture
      unless texture && face.get_attribute(DICT,'index') == i &&
             face.get_attribute(DICT,'sha256') == digest &&
             face.get_attribute(DICT,'credit') == row.fetch('credit','') &&
             [texture.image_width,texture.image_height] == row['size']
        raise '외벽사진 내장 재질 또는 출처 검증 실패'
      end
      unless signatures.key?(digest)
        bytes = texture.image_rep.data
        raise '저장된 외벽사진 픽셀이 없습니다' if bytes.empty?
        signatures[digest] = Digest::SHA256.hexdigest(bytes)
      end
      helper = face.get_UVHelper(true,false)
      samples.each do |p,u,v,_|
        q = helper.get_front_UVQ(p)
        raise '외벽사진 UV 오류' if q.z.to_f.abs < 1e-12
        max_px = [max_px,(q.x/q.z-u).abs*texture.image_width,(q.y/q.z-v).abs*texture.image_height].max
      end
    end
    raise '외벽사진 투영 오차 0.5픽셀 이상' unless max_px < 0.5
    {applied:rows.length,images:signatures.length,roofs:rows.count { |r| r['roof'] },
     pixelHashes:signatures,uvErrorPx:max_px}
  end
end
