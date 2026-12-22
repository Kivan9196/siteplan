# frozen_string_literal: true

module SitePlanWater
  extend self
  SURFACE = '28_수면'
  SHORE = '29_물가 경계'
  CANDIDATE = '30_위성 물 후보 (WorldCover 2021 검토선)'

  def support_group(parent, row, role)
    g = parent.entities.add_group
    g.name = row['id']
    g.set_attribute('siteplan', 'supportId', row['id'])
    g.set_attribute('siteplan', 'source', row['source'])
    g.set_attribute('siteplan', 'role', role)
    g
  end

  def generate(model, data)
    hydro = data['hydro']
    return unless hydro
    rows = hydro.fetch('surfaces', [])
    if rows.any? { |row| row['shoreOutput'] }
      group = SitePlanDetail.layer(model, SHORE)
      rows.select { |row| row['shoreOutput'] }.each do |row|
        outline = support_group(group, row, 'shore')
        row['shore'].each do |line|
          outline.entities.add_edges(line.map { |x, y| SitePlanSiteModel.point([x, y, row['height']]) })
        end
      end
    end
    candidates = hydro.fetch('candidates', []).reject { |row| row.fetch('reviewLines', []).empty? }
    if candidates.any?
      group = SitePlanDetail.layer(model, CANDIDATE, false)
      candidates.each do |row|
        outline = support_group(group, row, 'candidate')
        row['reviewLines'].each do |line|
          points = line.map { |p| SitePlanSiteModel.point(p) }
          points << points.first if points.first != points.last
          outline.entities.add_edges(points)
        end
      end
    end
  end

  def verify(model, data)
    return unless data['hydro']
    groups = model.entities.grep(Sketchup::Group).to_h { |group| [group.name, group] }
    rows = data['hydro'].fetch('surfaces', [])
    expected = {
      SURFACE => rows.select { |row| row['surfaceOutput'] },
      SHORE => rows.select { |row| row['shoreOutput'] },
      CANDIDATE => data['hydro'].fetch('candidates', []).reject { |row| row.fetch('reviewLines', []).empty? }
    }
    actual_areas = {}
    expected.each do |name, records|
      found = groups[name]
      objects = found ? found.entities.grep(Sketchup::Group) : []
      grouped = objects.group_by { |g| g.get_attribute('siteplan','supportId') }
      raise "#{name} 지지면 ID 불일치" unless grouped.keys.sort == records.map { |row| row['id'] }.sort
      records.each do |row|
        parts = grouped.fetch(row['id'])
        if name == SURFACE
          surface = parts.select { |g| g.name == '수면' }.flat_map { |g| g.entities.grep(Sketchup::Face).select { |f| f.normal.z>0.99999 } }
          area = surface.sum(&:area)*0.0254**2
          raise '수면 삼각면·섬 구멍 면적 불일치' unless (area-row.fetch('outputArea',row['area'])).abs<0.02
          raise '수면 표고 불일치' unless surface.all? { |face|
            face.vertices.all? { |vertex| (vertex.position.z.to_m-row['height']).abs < 0.0001 }
          }
          actual_areas[row['id']] = area.round(4)
        else
          raise "#{name} 선 누락" if parts.first.entities.grep(Sketchup::Edge).empty?
        end
      end
    end
    {surface: expected[SURFACE].size, shore: expected[SHORE].size, candidate: expected[CANDIDATE].size,
     area_m2: actual_areas}
  end
end
