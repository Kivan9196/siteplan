# frozen_string_literal: true
# Confidence display on the generated object only. No changes to mesh or materials.
module SitePlanConfidence
  extend self
  KEY = 'siteplan.source.review'
  LEVELS = {
    'record'=>['등록 자료','#1C9568'], 'derived'=>['자료 보간·가공','#3279CE'],
    'estimate'=>['규칙 추정','#ED911E'], 'review'=>['확인 필요','#D04B53']
  }.freeze

  def items(model)
    model.entities.grep(Sketchup::Group).each do |group|
      next unless group.valid?
      group.entities.each do |item|
        next unless item.is_a?(Sketchup::Group) || item.is_a?(Sketchup::ComponentInstance)
        level = item.get_attribute('siteplan','confidence')
        next unless LEVELS.key?(level)
        yield group,item,level
      end
    end
  end

  def outside?(view,root,item)
    box=item.bounds
    return false unless box.valid?
    world=8.times.map { |i| box.corner(i).transform(root.transformation) }
    cam=view.camera
    return false if world.any? { |p| (p-cam.eye).dot(cam.direction)<=0 }
    screen=world.map { |p| view.screen_coords(p) }
    screen.all? { |p| p.x < -12 } || screen.all? { |p| p.y < -12 } ||
      screen.all? { |p| p.x > view.vpwidth+12 } || screen.all? { |p| p.y > view.vpheight+12 }
  end

  def apply(model, mode)
    return unless model.valid? && Sketchup.active_model==model
    prior=model.get_attribute(KEY,'mode')
    return if mode==prior && mode!='view'
    model.start_operation('자료 신뢰도',true)
    begin
      if prior
        items(model) do |_root,item,_level|
          name=item.get_attribute(KEY,'tag')
          if name
            item.layer=model.layers[name] || model.layers[0]
            item.delete_attribute(KEY,'tag')
          end
          if item.get_attribute(KEY,'hidden')
            item.hidden=false
            item.delete_attribute(KEY,'hidden')
          end
        end
        if prior=='colors'
          model.rendering_options['DisplayColorByLayer']=model.get_attribute(KEY,'color',false)
          model.delete_attribute(KEY,'color')
        end
        model.delete_attribute(KEY,'mode')
      end
      if mode
        found=0
        tags={}
        items(model) do |root,item,level|
          next if root.hidden? || !root.layer.visible? || item.hidden? || !item.layer.visible?
          found+=1
          if mode=='colors'
            tags[level] ||= begin
              title,hex=LEVELS.fetch(level)
              label="지적도 및 대지 생성 · 신뢰도 · #{title}"
              existing=model.layers.find { |t| t.get_attribute(KEY,'kind')==level }
              unless existing
                suffix=0
                while model.layers[label]
                  suffix+=1
                  label="지적도 및 대지 생성 · 신뢰도 · #{title} #{suffix}"
                end
                existing=model.layers.add(label)
                existing.set_attribute(KEY,'kind',level)
                existing.color=Sketchup::Color.new(hex)
              end
              existing.visible=true
              existing
            end
            item.set_attribute(KEY,'tag',item.layer.name)
            item.layer=tags.fetch(level)
          elsif mode=='view' ? outside?(model.active_view,root,item) : (level=='estimate' || item.get_attribute('siteplan','inferred')=='1')
            item.set_attribute(KEY,'hidden',true)
            item.hidden=true
          end
        end
        raise '신뢰도 정보가 있는 새 결과를 열어 주세요.' if found.zero?
        if mode=='colors'
          model.set_attribute(KEY,'color',model.rendering_options['DisplayColorByLayer'])
          model.rendering_options['DisplayColorByLayer']=true
        end
        model.set_attribute(KEY,'mode',mode)
      end
      model.commit_operation
    rescue StandardError
      model.abort_operation
      raise
    end
    model.active_view.invalidate
  end

  class Restore < Sketchup::ModelObserver
    def onPreSaveModel(model)
      SitePlanConfidence.apply(model,nil) if model.get_attribute(KEY,'mode')
    end
  end

  def install(model,menu)
    model.add_observer(Restore.new)
    sub=menu.add_submenu('자료 신뢰도')
    [['신뢰도 색상 보기','colors'],['추정 요소 숨기기','hide'],['현재 화면 밖 숨기기 (고정)','view'],['기본 표시 복원',nil]].each do |label,mode|
      id=sub.add_item(label) do
        begin
          apply(model,mode)
        rescue StandardError => exc
          UI.messagebox(exc.message)
        end
      end
      sub.set_validation_proc(id) { model.valid? && model.get_attribute(KEY,'mode')==mode ? MF_CHECKED : MF_UNCHECKED }
    end
    sub.add_item('색상과 판단 기준') do
      UI.messagebox("녹색 · 등록 자료    파랑 · 자료 보간·가공\n주황 · 규칙 추정    빨강 · 확인 필요\n건물은 높이, 수목과 가로등은 위치, 지형과 도로는 형상 근거를 표시합니다.\n가로수와 가로등의 치수는 실측 자료가 없으면 추정입니다.")
    end
  end
end
