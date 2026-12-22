# frozen_string_literal: true
require 'sketchup.rb'
require 'json'

# Start on a disposable copy of a saved plan via -RubyStartup.
UI.start_timer(2,false) do
  model = Sketchup.active_model
  folder = ENV.fetch('SITEPLAN_SITE_RUN')
  label = ENV.fetch('SITEPLAN_CHECK_PLAN')
  next if model.path.empty? || !File.identical?(model.path,File.join(folder,label+'.skp'))
  begin
    groups = model.entities.grep(Sketchup::Group)
    plan = groups.find { |g| g.get_attribute('siteplan','plan') }
    outer = groups.find { |g| g.get_attribute('siteplan','outer') }
    site = groups.find { |g| g.name == '01_현황지형' }
    blocks = groups.find { |g| g.name == '05_주변건물' }.entities.grep(Sketchup::Group)
    pad = plan.entities.grep(Sketchup::Group).find { |g| g.name.start_with?('계획 평탄면') }
    area = pad.entities.grep(Sketchup::Face).sum { |f| f.area*f.normal.z.abs } * 0.0254**2
    terrain = outer.entities.grep(Sketchup::Group).flat_map { |g| g.entities.grep(Sketchup::Face) }
    raise '지형 재질 확인' unless terrain.all? { |f| f.material && f.material.texture }
    raise '전환 상태 확인' if !site.hidden? || plan.hidden? || outer.hidden?
    raise '계획면 면적 확인' if (area-model.get_attribute('siteplan','siteArea_m2')).abs>0.01
    raise '대상 건물 확인' unless blocks.all? { |g| g.hidden? == g.get_attribute('siteplan','target') }
    report = {area:area,hidden:blocks.count(&:hidden?),buildings:blocks.size,outer:terrain.size,
              sides:plan.entities.grep(Sketchup::Group).reject { |g| g==pad }.sum { |g| g.entities.grep(Sketchup::Face).size },
              slope:plan.get_attribute('siteplan','slope'),level:plan.get_attribute('siteplan','level_m')}
    File.write(File.join(folder,label+'.json'),JSON.generate(report))
  rescue StandardError => e
    File.write(File.join(folder,label+'.log'),e.message)
  ensure
    UI.start_timer(1,false) { Sketchup.quit if Sketchup.active_model==model && !model.modified? }
  end
end
